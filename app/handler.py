"""Lambda entry point: serves the site, the API, and internal pipeline events."""
import base64
import json
import os
import secrets
import time
import traceback
from datetime import datetime, timedelta, timezone

import store

STEPS = [
    ("listen", "Intake agent reads the parent's words", "Strands Agent + Amazon Bedrock (structured output)"),
    ("rules", "Rule engine applies safe-sleep rules", "Python code, no model"),
    ("debate", "Family voice and Safety reviewer debate", "Two Strands Agents"),
    ("guard", "Moderator writes the plan, code guard checks it", "Strands Agent with a tool + Python guard"),
    ("schedule", "First-week nap checks are scheduled", "Amazon EventBridge Scheduler"),
]

ESCALATION = ("Pick the baby up now. Place them on their back on the bare crib, check breathing and color, "
              "tell the lead teacher, and write it in the sleep log. Tell the family at pickup.")

HTML_CACHE = None


def _now():
    return datetime.now(timezone.utc)


def _iso(dt=None):
    return (dt or _now()).isoformat(timespec="seconds")


def _resp(status, body, extra_headers=None):
    h = {"content-type": "application/json", "access-control-allow-origin": "*",
         "access-control-allow-headers": "content-type,x-api-key"}
    if extra_headers:
        h.update(extra_headers)
    return {"statusCode": status, "headers": h, "body": json.dumps(body, ensure_ascii=False)}


def _html():
    global HTML_CACHE
    if HTML_CACHE is None:
        here = os.path.dirname(os.path.abspath(__file__))
        for p in (os.path.join(here, "..", "web", "index.html"), os.path.join(here, "web", "index.html"),
                  os.path.join(os.getcwd(), "web", "index.html")):
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    HTML_CACHE = f.read()
                break
        else:
            HTML_CACHE = "<!doctype html><title>First Day</title><p>Site file missing.</p>"
    return {"statusCode": 200, "headers": {"content-type": "text/html; charset=utf-8"}, "body": HTML_CACHE}


def _body(event):
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def new_doc(pid, parent_text):
    return {
        "id": pid, "created_at": _iso(), "status": "queued", "parent_text": parent_text,
        "steps": [{"key": k, "label": l, "status": "pending", "ms": None, "engine": e} for k, l, e in STEPS],
        "facts": None, "rules": [], "risk": None, "debate": [], "guard": None, "plan": None, "checks": [],
        "care_url": f"/care/{pid}", "timings_ms": {"total": 0}, "error": None,
    }


def _start_plan(body):
    text = (body.get("parent_text") or "").strip()
    if not text:
        return None, _resp(400, {"error": "parent_text is required"})
    text = text[:4000]
    pid = secrets.token_hex(4)
    store.put_plan(new_doc(pid, text))
    import boto3
    boto3.client("lambda").invoke(FunctionName=os.environ["FUNCTION_ARN"], InvocationType="Event",
                                  Payload=json.dumps({"type": "work", "id": pid}).encode())
    return pid, None


# ---------------- pipeline ----------------

def _step(doc, key, status, ms=None):
    for s in doc["steps"]:
        if s["key"] == key:
            s["status"] = status
            if ms is not None:
                s["ms"] = ms


def run_pipeline(pid, schedule=True):
    import agents
    import guard
    import rules as rule_engine

    doc = store.get_plan(pid)
    t0 = store.now_ms()
    try:
        # 1 listen
        doc["status"] = "listening"; _step(doc, "listen", "running"); store.put_plan(doc)
        t = store.now_ms()
        facts = agents.run_intake(doc["parent_text"])
        doc["facts"] = guard.clean(facts); _step(doc, "listen", "done", store.now_ms() - t)

        # 2 rules
        doc["status"] = "rules"; _step(doc, "rules", "running"); store.put_plan(doc)
        t = store.now_ms()
        ev = rule_engine.evaluate(facts)
        doc["rules"], doc["risk"] = ev["rules"], ev["risk"]
        _step(doc, "rules", "done", store.now_ms() - t)

        if ev["checks"] == 0:  # not about an infant: nothing to plan, finish cleanly
            for k in ("debate", "guard", "schedule"):
                _step(doc, k, "done", 0)
            doc["plan"] = {"caregiver_summary": "This message does not describe a baby under 12 months, so no safe-sleep plan is needed.",
                           "note_to_parent": "", "note_to_parent_english": "", "placement": "back",
                           "allowed_in_crib": [], "transition_tips": []}
            doc["guard"] = {"passed": True, "attempts": 0, "problems": []}
            doc["checks"] = []
            doc["status"] = "done"; store.put_plan(doc)
            return doc

        # 3 debate
        doc["status"] = "debating"; _step(doc, "debate", "running"); store.put_plan(doc)
        t = store.now_ms()
        doc["debate"] = guard.clean(agents.run_debate(facts, doc["rules"]))
        _step(doc, "debate", "done", store.now_ms() - t)

        # 4 moderator + guard
        doc["status"] = "guarding"; _step(doc, "guard", "running"); store.put_plan(doc)
        t = store.now_ms()
        attempts, problems_all, plan, problems = 0, [], None, None
        for _ in range(2):
            attempts += 1
            plan = guard.clean(agents.run_moderator(facts, doc["rules"], doc["debate"], problems))
            ok, problems = guard.check(plan, doc["rules"], facts)
            problems_all += problems
            if ok:
                break
        else:
            plan = rule_engine.safe_plan(facts, doc["rules"])
            problems_all.append("Moderator failed twice; code wrote the plan from rule text.")
            ok = False
        doc["plan"] = plan
        doc["guard"] = {"passed": ok, "attempts": attempts, "problems": problems_all}
        doc["debate"].append({"speaker": "moderator", "name": "Moderator", "text": plan["caregiver_summary"]})
        _step(doc, "guard", "done", store.now_ms() - t)

        # 5 schedule
        doc["status"] = "scheduling"; _step(doc, "schedule", "running"); store.put_plan(doc)
        t = store.now_ms()
        n = ev["checks"]
        gap = int(os.environ.get("DEMO_CHECK_MINUTES", "1"))
        base = _now().replace(second=0, microsecond=0) + timedelta(minutes=2)
        checks = []
        for i in range(1, n + 1):
            due = base + timedelta(minutes=gap * (i - 1))
            cid = f"c{i}"
            checks.append({"check_id": cid, "label": f"Nap check {i}", "due_at": _iso(due), "status": "scheduled",
                           "position": None, "face_clear": None, "confirmed_at": None, "action": None})
            if schedule:
                store.create_schedule(f"fd-{pid}-{cid}", due, {"type": "check_due", "id": pid, "check_id": cid})
        doc["checks"] = checks
        _step(doc, "schedule", "done", store.now_ms() - t)

        doc["status"] = "done"
    except Exception as e:
        traceback.print_exc()
        doc["status"] = "error"
        doc["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        for s in doc["steps"]:
            if s["status"] == "running":
                s["status"] = "error"
    doc["timings_ms"] = {"total": store.now_ms() - t0}
    store.put_plan(doc)
    return doc


def _check_due(pid, cid):
    doc = store.get_plan(pid)
    if not doc:
        return
    for c in doc.get("checks", []):
        if c["check_id"] == cid and c["status"] == "scheduled":
            c["status"] = "due"
    store.put_plan(doc)


def _confirm(pid, body):
    doc = store.get_plan(pid)
    if not doc:
        return _resp(404, {"error": "plan not found"})
    cid = body.get("check_id")
    pos = (body.get("position") or "").lower()
    face = bool(body.get("face_clear"))
    for c in doc.get("checks", []):
        if c["check_id"] == cid:
            c["position"], c["face_clear"], c["confirmed_at"] = pos, face, _iso()
            c["by"] = (body.get("by") or "")[:60]
            if pos == "back" and face:
                c["status"], c["action"] = "done", "On back, face clear. Logged."
            else:
                if face and (doc.get("facts") or {}).get("can_roll") and pos != "back":
                    c["status"], c["action"] = "done", "Rolled on their own and face is clear, so they may stay (AAP 2022). Logged."
                else:
                    c["status"], c["action"] = "escalated", ESCALATION
            store.put_plan(doc)
            return _resp(200, doc)
    return _resp(404, {"error": "check not found"})


# ---------------- entry ----------------

def handler(event, context):
    etype = event.get("type")
    if etype == "work":
        run_pipeline(event["id"])
        return {"ok": True}
    if etype == "check_due":
        _check_due(event["id"], event["check_id"])
        return {"ok": True}

    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/").rstrip("/") or "/"
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}

    try:
        if method == "OPTIONS":
            return _resp(204, {})
        if method == "GET" and (path == "/" or path.startswith("/care/") or path.startswith("/plan/")):
            return _html()
        if path == "/api/health":
            return _resp(200, {"ok": True, "model": os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-4-6"),
                               "region": os.environ.get("AWS_REGION")})
        if method == "POST" and path == "/api/plan":
            pid, err = _start_plan(_body(event))
            return err or _resp(202, {"id": pid})
        if method == "GET" and path.startswith("/api/plan/"):
            doc = store.get_plan(path.split("/")[-1])
            return _resp(200, doc) if doc else _resp(404, {"error": "plan not found"})
        if method == "POST" and path.startswith("/api/check/"):
            return _confirm(path.split("/")[-1], _body(event))
        if method == "POST" and path == "/api/keys":
            key = "fd_" + secrets.token_hex(12)
            store.put_key(key, (_body(event).get("name") or "")[:60])
            return _resp(200, {"api_key": key, "created_at": _iso()})
        if path.startswith("/v1/"):
            if not store.use_key(headers.get("x-api-key", "")):
                return _resp(401, {"error": "missing or unknown api key"})
            if method == "POST" and path == "/v1/plan":
                pid, err = _start_plan(_body(event))
                return err or _resp(202, {"id": pid, "poll": f"/v1/plan/{pid}"})
            if method == "GET" and path.startswith("/v1/plan/"):
                doc = store.get_plan(path.split("/")[-1])
                return _resp(200, doc) if doc else _resp(404, {"error": "plan not found"})
        return _resp(404, {"error": "not found"})
    except Exception as e:
        traceback.print_exc()
        return _resp(500, {"error": f"{type(e).__name__}"})
