# First Day: build contract (internal, deleted before submission)

One Python 3.12 Lambda (x86_64, us-west-2) behind a Lambda Function URL serves the site AND the API. Same origin, no CORS needed (still send `Access-Control-Allow-Origin: *` on /v1/*).

## Files and owners
- `app/handler.py`  router: `handler(event, context)`. Function URL payload v2 (`event["rawPath"]`, `event["requestContext"]["http"]["method"]`, `event["body"]`, `event["isBase64Encoded"]`, `event["headers"]`). Also handles internal events: `{"type":"work","id":...}` (async self-invoke) and `{"type":"check_due","id":...,"check_id":...}` (from EventBridge Scheduler).
- `app/agents.py`   Strands agents: intake, advocate, safety reviewer, moderator.
- `app/rules.py`    deterministic safe-sleep rule engine (no model).
- `app/guard.py`    code check on the moderator's conclusion.
- `app/store.py`    DynamoDB + Scheduler helpers.
- `web/index.html`  the whole site (landing + app + care page + developer section). Inline CSS and JS. The Lambda reads it from `web/index.html` packaged next to `app/` (path: `os.path.join(os.path.dirname(__file__), "..", "web", "index.html")`, fall back to `./web/index.html`).
- `infra/deploy.py` boto3 deploy (owner: lead).

## Env vars (set by deploy)
`TABLE_NAME`, `FUNCTION_ARN`, `SCHEDULER_ROLE_ARN`, `MODEL_ID` (default `us.anthropic.claude-sonnet-4-6`), `FAST_MODEL_ID` (default same), `AWS_REGION` (us-west-2, provided by Lambda), `DEMO_CHECK_MINUTES` (default "1").

## DynamoDB table (single table, on-demand)
`pk` (S) only. Items: `plan#<id>` (whole plan JSON in attribute `doc` as a string), `key#<api_key>` (`name`, `created_at`, `uses` N).

## Routes
| Method | Path | Body / headers | Returns |
| --- | --- | --- | --- |
| GET | `/` and `/care/<id>` and `/plan/<id>` | | `web/index.html` (text/html). JS routes on `location.pathname` |
| GET | `/api/health` | | `{"ok":true,"model":MODEL_ID,"region":...}` |
| POST | `/api/plan` | `{"parent_text": str (<= 4000 chars), "caregiver_name"?: str}` | `{"id": "<8 hex>"}` 202. Creates the plan doc with status `queued`, then async-invokes itself with `{"type":"work","id":id}` |
| GET | `/api/plan/<id>` | | the Plan doc (below) |
| POST | `/api/check/<id>` | `{"check_id": str, "position": "back"|"side"|"tummy", "face_clear": bool, "by"?: str}` | Plan doc. If position != "back" or face_clear false, check.status = "escalated" with code-written action text |
| POST | `/api/keys` | `{"name"?: str}` | `{"api_key":"fd_<24 hex>","created_at":...}` |
| POST | `/v1/plan` | header `x-api-key` | same as /api/plan plus `"poll":"/v1/plan/<id>"`. 401 `{"error":"missing or unknown api key"}` |
| GET | `/v1/plan/<id>` | header `x-api-key` | Plan doc |

## Plan doc (JSON)
```json
{
  "id": "a1b2c3d4",
  "created_at": "ISO8601",
  "status": "queued|listening|rules|debating|guarding|scheduling|done|error",
  "parent_text": "...",
  "steps": [{"key":"listen","label":"Intake agent reads the parent's words","status":"pending|running|done|error","ms":1234,"engine":"Strands Agent + Bedrock"}],
  "facts": {
    "baby_name": "string or null",
    "age_weeks": 14,
    "home_sleep_position": "back|side|tummy|unknown",
    "swaddled_at_home": true,
    "can_roll": false,
    "medical_note_for_other_position": false,
    "soft_items_at_home": ["blanket"],
    "sleeps_in_at_home": "crib|bassinet|bed_with_parent|swing|car_seat|unknown",
    "parent_language": "es",
    "parent_language_name": "Spanish",
    "parent_quote": "verbatim sentence from the parent that carries the home position",
    "english_gloss": "English translation of that sentence"
  },
  "rules": [{"id":"R1","title":"Back to sleep, every sleep","verdict":"required|flag|ok","detail":"code-written sentence","source":{"name":"AAP 2022","url":"https://..."}}],
  "risk": {"level":"high|standard","reason":"code-written"},
  "debate": [{"speaker":"advocate|safety|moderator","name":"Family voice|Safety reviewer|Moderator","text":"..."}],
  "guard": {"passed": true, "attempts": 1, "problems": []},
  "plan": {
    "caregiver_summary": "English, 2-4 sentences",
    "note_to_parent": "in the parent's language",
    "note_to_parent_english": "...",
    "placement": "back",
    "allowed_in_crib": ["fitted sheet"],
    "transition_tips": ["..."]
  },
  "checks": [{"check_id":"c1","label":"Nap check 1","due_at":"ISO8601","status":"scheduled|due|done|escalated","position":null,"face_clear":null,"confirmed_at":null,"action":null}],
  "care_url": "/care/a1b2c3d4",
  "timings_ms": {"total": 0},
  "error": null
}
```
Status advances in this order and the doc is saved after every step so the UI can poll `GET /api/plan/<id>` every 1 s and animate the pipeline.

## Pipeline (worker)
1. listen: intake agent (Strands `Agent`, structured output Pydantic `InfantFacts`) reads parent text in any language.
2. rules: `rules.evaluate(facts)` returns rules + risk. Code only.
3. debate: Family voice (argues for continuity with the home routine and the parent's comfort) and Safety reviewer (argues for the rules), one turn each, both told the code-decided rules are fixed and not up for debate. Moderator (structured output `Conclusion`) writes the plan, has a `@tool lookup_rule(rule_id)`.
4. guard: `guard.check(conclusion, rules)`; placement must be "back" unless a medical note exists, crib items only from the allowed list, no text recommending tummy/side/soft items. On failure retry moderator once with the problems; second failure: code writes a safe plan from rule text. Record attempts.
5. scheduling: create 3 EventBridge Scheduler one-time schedules at now + DEMO_CHECK_MINUTES * n (n=1..3, rounded up to the next whole minute + 1), target FUNCTION_ARN, input `{"type":"check_due",...}`, `ActionAfterCompletion: DELETE`, group `default`, name `fd-<id>-<check_id>`. High risk gets 3 checks, standard gets 2.
6. done.

Tagline: "Two agents argue. The safe-sleep rules decide."
