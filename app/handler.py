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
                _start_watch(doc, pid, cid, due)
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
    try:
        doc["failovers"] = list(agents.FAILOVERS); agents.FAILOVERS.clear()
    except Exception:
        doc["failovers"] = []
    _metrics(doc)
    if doc["status"] == "done":
        doc["record_url"] = f"/api/plan/{pid}/download"
    store.put_plan(doc)
    if doc["status"] == "done":
        _save_record(doc)
    return doc


def _metrics(doc):
    """CloudWatch Embedded Metric Format: one log line becomes real CloudWatch metrics, no extra API calls."""
    steps = {x["key"]: (x.get("ms") or 0) for x in doc.get("steps", [])}
    g = doc.get("guard") or {}
    print(json.dumps({
        "_aws": {"Timestamp": store.now_ms(), "CloudWatchMetrics": [{
            "Namespace": "FirstDay", "Dimensions": [["Status"]],
            "Metrics": [{"Name": n, "Unit": u} for n, u in (
                ("PlanLatencyMs", "Milliseconds"), ("IntakeMs", "Milliseconds"), ("DebateMs", "Milliseconds"),
                ("GuardMs", "Milliseconds"), ("GuardAttempts", "Count"), ("ModelFailovers", "Count"),
                ("HighRiskPlans", "Count"), ("PlansCompleted", "Count"))]}]},
        "Status": doc.get("status"), "PlanId": doc.get("id"),
        "PlanLatencyMs": doc["timings_ms"]["total"], "IntakeMs": steps.get("listen", 0),
        "DebateMs": steps.get("debate", 0), "GuardMs": steps.get("guard", 0),
        "GuardAttempts": g.get("attempts", 0), "ModelFailovers": len(doc.get("failovers") or []),
        "HighRiskPlans": 1 if (doc.get("risk") or {}).get("level") == "high" else 0,
        "PlansCompleted": 1 if doc.get("status") == "done" else 0,
    }))


def _clock_backup(doc):
    """Backup for EventBridge Scheduler: any check past its time is shown as due even if the callback is late."""
    changed = False
    for c in doc.get("checks") or []:
        if c.get("status") == "scheduled" and c.get("due_at") and c["due_at"] <= _iso():
            c["status"], c["due_by"] = "due", "clock backup"
            changed = True
    return changed


def _save_record(doc):
    """Keep a permanent copy of the finished plan in Amazon S3 (the family's and the room's record)."""
    bucket = os.environ.get("BUCKET")
    if not bucket:
        return
    try:
        import boto3
        boto3.client("s3").put_object(Bucket=bucket, Key=f"records/{doc['id']}.json",
                                      Body=json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"),
                                      ContentType="application/json")
    except Exception:
        traceback.print_exc()


def _download(pid):
    bucket = os.environ.get("BUCKET")
    if bucket:
        try:
            import boto3
            s3 = boto3.client("s3")
            doc = store.get_plan(pid)
            if doc:  # refresh so confirmed checks are included
                _save_record(doc)
            url = s3.generate_presigned_url("get_object", ExpiresIn=600, Params={
                "Bucket": bucket, "Key": f"records/{pid}.json",
                "ResponseContentDisposition": f'attachment; filename="first-day-plan-{pid}.json"'})
            return {"statusCode": 302, "headers": {"location": url}, "body": ""}
        except Exception:
            traceback.print_exc()
    doc = store.get_plan(pid)
    if not doc:
        return _resp(404, {"error": "plan not found"})
    return _resp(200, doc, {"content-disposition": f'attachment; filename="first-day-plan-{pid}.json"'})


# ---------------- MCP (streamable HTTP, stateless, JSON responses) ----------------

MCP_TOOLS = [
    {"name": "first_day_plan",
     "description": "Turn a parent's description of their baby (any language) into a first-week safe-sleep plan for "
                    "child care: typed facts, code-decided rules with sources, a two-agent debate, a guarded plan, "
                    "a note to the parent in their language, and scheduled nap checks. Takes about 25 seconds.",
     "inputSchema": {"type": "object", "properties": {"parent_text": {"type": "string", "description": "What the parent said"}},
                     "required": ["parent_text"]}},
    {"name": "first_day_rules",
     "description": "List the safe-sleep rules First Day applies, with their sources. Instant, no model.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def _mcp(body):
    rid, method, params = body.get("id"), body.get("method"), body.get("params") or {}
    if rid is None:  # notification
        return {"statusCode": 202, "headers": {}, "body": ""}
    def ok(result):
        return _resp(200, {"jsonrpc": "2.0", "id": rid, "result": result})
    if method == "initialize":
        return ok({"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "first-day", "version": "1.0.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": MCP_TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "first_day_rules":
            import rules as rule_engine
            return ok({"content": [{"type": "text", "text": json.dumps(rule_engine.RULE_TEXT, indent=2)}]})
        if name == "first_day_plan":
            text = (args.get("parent_text") or "").strip()[:4000]
            if not text:
                return ok({"isError": True, "content": [{"type": "text", "text": "parent_text is required"}]})
            pid = secrets.token_hex(4)
            store.put_plan(new_doc(pid, text))
            doc = run_pipeline(pid)
            out = {k: doc.get(k) for k in ("id", "status", "facts", "risk", "rules", "guard", "plan", "checks")}
            out["view"] = f"/plan/{pid}"
            return ok({"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                       "structuredContent": out})
        return _resp(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown tool"}})
    return _resp(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}})


def _start_watch(doc, pid, cid, due):
    """AWS Step Functions waits until the grace period ends, then calls back to mark an unconfirmed check missed."""
    sm = os.environ.get("STATE_MACHINE_ARN")
    if not sm:
        return
    try:
        import boto3
        grace = int(os.environ.get("GRACE_MINUTES", "2"))
        boto3.client("stepfunctions").start_execution(
            stateMachineArn=sm, name=f"fd-{pid}-{cid}",
            input=json.dumps({"id": pid, "check_id": cid,
                              "escalate_at": (due + timedelta(minutes=grace)).strftime("%Y-%m-%dT%H:%M:%SZ")}))
        doc["watch"] = "AWS Step Functions"
    except Exception as e:
        traceback.print_exc()
        doc["watch"] = f"watch not started: {type(e).__name__}"


def _check_missed(pid, cid):
    doc = store.get_plan(pid)
    if not doc:
        return
    grace = os.environ.get("GRACE_MINUTES", "2")
    for c in doc.get("checks", []):
        if c["check_id"] == cid and c["status"] in ("scheduled", "due"):
            c["status"] = "missed"
            c["action"] = (f"No confirmation within {grace} minutes of the due time. Go to the crib now, "
                           "then tell the lead teacher. Logged.")
    store.put_plan(doc)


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
    if etype == "check_missed":
        _check_missed(event["id"], event["check_id"])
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
        if path == "/mcp":
            if method == "POST":
                return _mcp(_body(event))
            return _resp(405, {"error": "POST JSON-RPC to /mcp"}, {"allow": "POST"})
        if method == "GET" and path == "/api/presets":
            import presets
            return _resp(200, {"presets": presets.PRESETS})
        if method == "GET" and path.startswith("/presets/") and path.endswith(".json"):
            import presets
            p = presets.find(path.split("/")[-1][:-5])
            if not p:
                return _resp(404, {"error": "preset not found"})
            return _resp(200, p, {"content-disposition": f'attachment; filename="first-day-preset-{p["key"]}.json"'})
        if method == "GET" and path.startswith("/api/plan/") and path.endswith("/download"):
            return _download(path.split("/")[-2])
        if method == "GET" and path.startswith("/v1/plan/") and path.endswith("/download"):
            if not store.use_key(headers.get("x-api-key", "")):
                return _resp(401, {"error": "missing or unknown api key"})
            return _download(path.split("/")[-2])
        if path == "/api/health":
            return _resp(200, {"ok": True, "model": os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-4-6"),
                               "backup_models": os.environ.get("BACKUP_MODEL_IDS", "global.anthropic.claude-sonnet-4-6,us.anthropic.claude-haiku-4-5-20251001-v1:0").split(","),
                               "region": os.environ.get("AWS_REGION"),
                               "services": ["Strands Agents", "Amazon Bedrock", "AWS Lambda", "Amazon DynamoDB",
                                            "Amazon EventBridge Scheduler", "AWS Step Functions", "Amazon S3", "Amazon CloudWatch", "AWS X-Ray", "MCP"],
                               "observability": {"metrics_namespace": "FirstDay", "logs": "/aws/lambda/first-day", "tracing": "AWS X-Ray active"},
                               "backups": {"models": "3-model failover chain", "scheduler": "clock backup on read",
                                           "records": "S3 copy of every finished plan", "missed_checks": "Step Functions watcher", "table": "DynamoDB point-in-time recovery"}})
        if method == "POST" and path == "/api/plan":
            pid, err = _start_plan(_body(event))
            return err or _resp(202, {"id": pid})
        if method == "GET" and path.startswith("/api/plan/"):
            doc = store.get_plan(path.split("/")[-1])
            if doc and _clock_backup(doc):
                store.put_plan(doc)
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
