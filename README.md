# First Day

**Two agents argue. The safe-sleep rules decide.**

A parent describes their baby in their own words, in any language. A team of Strands agents turns that into a first-week safe-sleep plan for the child care room, and EventBridge Scheduler books the extra nap checks that the caregiver confirms from a phone.

Live: https://nf6sfjvxihxwphmqguha4nwmcy0dvdhy.lambda-url.us-west-2.on.aws/

Code: https://github.com/usv240/first-day

Built in 60 minutes at the AWS re:Invent 2026 Builder Loft, Agent Dash (Day 1), by one builder directing parallel Claude Code agents (backend, frontend, infrastructure, and an independent judge that audited each version). Every commit in this repo is timestamped inside the session window.

## Why the first day

| Finding | Source |
| --- | --- |
| 20.4% of SIDS deaths in the study happened in child care | Moon, Patel, McDermott Shaefer. *Pediatrics* 2000;106(2):295-300. [doi:10.1542/peds.106.2.295](https://doi.org/10.1542/peds.106.2.295) |
| Of the child care deaths where time in care was known, about a third happened in the first week, and about half of those on the first day | Same study |
| Babies placed on their stomach who were not used to it had a much higher risk | Same study; [AAP 2022 policy statement](https://doi.org/10.1542/peds.2022-057990) |
| Federal child care funding requires states to cover safe sleep and SIDS prevention | [45 CFR 98.41](https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-A/part-98/subpart-E/section-98.41) |

The riskiest moment is the gap between how a baby sleeps at home and how it sleeps in care. That gap is usually described by a parent at drop-off, in a hurry, sometimes in a language the caregiver does not speak. First Day reads that description and makes the gap visible before the first nap.

## Where it fits next to existing tools

Sleep-check timers, digital nap logs and paper sleep charts record what happens during a nap. First Day works one step earlier, at enrollment, and then keeps watch through the first week. It adds to the log a room already keeps.

| What the room needs | Sleep-check timers and nap logs | First Day |
| --- | --- | --- |
| Know the baby's home routine before the first nap | Entered by staff, if asked | Read from the parent's own words, with the sentence quoted |
| Families who speak another language | Staff language | Any language in, and a note back in the parent's language |
| Spot the home and care mismatch research flags as highest risk | Up to staff judgment | Flagged by code, with the source linked |
| Extra checks in the first week | A fixed timer | Booked per baby by EventBridge Scheduler, more for a higher-risk week |
| A check nobody answered | Seen when someone looks | Step Functions marks it missed after two minutes and writes the next action |
| Fit into other software | Inside one app | REST API with keys, and an MCP tool any agent can call |

## How it works

```mermaid
flowchart LR
    classDef code fill:#e8f0ea,stroke:#2f6b4f
    P["Parent's words<br/>(any language)"] --> I["Intake agent<br/>Strands + Bedrock<br/>structured output"]
    I --> R["Rule engine<br/>plain Python<br/>AAP 2022, CFOC 3.1.4"]
    R --> D1["Family voice agent"]
    R --> D2["Safety reviewer agent"]
    D1 --> M["Moderator agent<br/>tool: lookup_rule"]
    D2 --> M
    M --> G{"Guard<br/>plain Python"}
    G -- "fails" --> M
    G -- "passes" --> S["DynamoDB<br/>plan saved"]
    S --> E["EventBridge Scheduler<br/>one-time nap checks"]
    E --> L["Lambda marks check due"]
    L --> C["Caregiver's phone<br/>confirms: on back, face clear"]
```

1. **Listen.** The intake agent reads the parent's message and returns typed facts (age, usual sleep position at home, swaddling, rolling, soft items) plus the exact sentence it relied on and an English gloss.
2. **Decide.** A rule engine in plain Python applies published guidance. The model never decides what is safe.
3. **Argue.** Two agents debate how to run the first week: one speaks for the family's routine, one for the safety rules. Both are told the rules are fixed. A moderator agent writes the plan and a note to the parent in the parent's language.
4. **Check.** A guard in plain Python rejects any plan that places the baby anywhere but on its back (unless there is a written medical exception) or allows items outside the safe list. It retries once, then falls back to a plan written from the rule text.
5. **Act.** The plan is saved, and EventBridge Scheduler books one-time nap checks that call the Lambda back. The caregiver scans a QR code and confirms each check from a phone. Anything other than "on back, face clear" is escalated with a written action.

## AWS and Strands, and why each one

| Piece | Role |
| --- | --- |
| Strands Agents | Four agents: intake (structured output), Family voice, Safety reviewer, moderator (structured output plus a `@tool`) |
| Amazon Bedrock | Claude Sonnet 4.6 in us-west-2 for reading any language and writing the parent note |
| AWS Lambda + Function URL | One function serves the website, the API and the background worker (async self-invoke) |
| Amazon DynamoDB | Plans, check confirmations and API keys |
| Amazon CloudWatch and AWS X-Ray | Metrics from one structured log line per plan, and traces for every request |
| Amazon S3 | A permanent JSON record of every finished plan, downloadable from the site through a short-lived presigned link |
| Amazon EventBridge Scheduler | One-time schedules per nap check that call the Lambda back at the right minute, then delete themselves |
| Python rule engine and guard | Every safety decision, with its source |

## Built to stay up

| Area | What First Day does |
| --- | --- |
| Model backups | Every agent call runs through a failover chain: Claude Sonnet 4.6 (US cross-region), then Sonnet 4.6 (global cross-region), then Claude Haiku 4.5. Each switch is logged and shown on the plan |
| Safety backup | If the moderator's plan fails the guard twice, code writes the plan from the rule text |
| Scheduler backup | If an EventBridge Scheduler callback is late, any check past its time shows as due the next time the plan is read |
| Missed-check watcher | AWS Step Functions starts one execution per nap check. It waits until two minutes after the due time, then marks the check missed and escalates it if nobody confirmed it |
| Data backups | DynamoDB point-in-time recovery (35 days), plus a JSON copy of every finished plan in Amazon S3 |
| Observability | CloudWatch metrics in the `FirstDay` namespace (plan latency, intake, debate and guard time, guard attempts, model failovers, high-risk plans) through Embedded Metric Format, AWS X-Ray active tracing, and every step timed on screen |
| Scale | Lambda scales per request, DynamoDB is on-demand, and each nap check is its own one-time schedule that deletes itself. One command deploys it all: `python infra/deploy.py` |

Check it live: `GET /api/health` lists the models, services, backups and observability settings.

## Use it as a service

Request a key on the site (Developers section), then:

```bash
curl -X POST "$URL/v1/plan" -H "x-api-key: $KEY" -H "content-type: application/json" \
  -d '{"parent_text": "My son Leo is 10 weeks old and sleeps on his side at home."}'
curl "$URL/v1/plan/<id>" -H "x-api-key: $KEY"
```

### As an MCP tool for any agent

First Day is also a live MCP server (streamable HTTP, stateless). Point Claude Code, Kiro, Amazon Q or a Strands agent at `$URL/mcp`:

```json
{ "mcpServers": { "first-day": { "type": "http", "url": "https://nf6sfjvxihxwphmqguha4nwmcy0dvdhy.lambda-url.us-west-2.on.aws/mcp" } } }
```

Tools: `first_day_plan` (the full pipeline, about 25 seconds) and `first_day_rules` (the rule text and sources, instant).

### Demo presets

Four parent messages (Spanish, English, Hindi) are on the site to view, download as JSON and run: `GET /api/presets`, `GET /presets/<key>.json`. Every finished plan downloads as JSON from `GET /api/plan/<id>/download`.

## Reuse this pattern

The engine is "the model listens, code decides, agents explain, a schedule follows up". To point it at another handover with a known risk window, change two files:

- `app/rules.py`: the rules and their sources
- `app/agents.py`: the facts schema and the two debate positions

Examples: a medication handover between hospital shifts, a new worker's first week on a construction site, a dog's first night at a boarding kennel.

## Run it yourself

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), AWS credentials with Bedrock model access to Claude Sonnet 4.6 in us-west-2.

```bash
python infra/deploy.py          # creates the table, roles, Lambda and public URL; prints the URL
python app/smoke.py             # runs the full agent pipeline locally against Bedrock, no AWS resources needed
```

## Testing

- `python app/test_guard.py` runs 11 offline checks of the guard and the rule engine (no AWS, no model): tummy placement rejected, a pillow rejected, "prevents SIDS" rejected, a clean plan passes, a non-infant message schedules nothing.
- `python app/smoke.py` runs a Spanish-language parent message through all four agents, the rule engine and the guard, and prints the plan.
- Open the site with `?mock=1` to see the full interface with a recorded plan and no backend.

## Limits

- First Day supports supervision and record keeping. It does not diagnose, and it is not medical advice.
- API keys are self-serve for the demo and the website's own `/api/plan` route is open, so anyone at the event can try it. Production use would add Cognito sign-in and usage plans.
- Messages that do not describe a baby under 12 months finish with no plan and no nap checks.
- The guard checks the placement, the crib items and the English text. The note in the parent's language is written from the same checked plan by the same model call, and is shown next to its English copy so staff can compare.
- The demo compresses the check interval to one minute so a full cycle fits in a live demo.
- State licensing rules vary. The rule engine uses national guidance (AAP 2022, Caring for Our Children 3.1.4.1 and 3.1.4.2) and is built to take a state's rules as another file.

## References

- Moon RY, Carlin RF, Hand I. Sleep-Related Infant Deaths: Updated 2022 Recommendations. *Pediatrics* 2022;150(1):e2022057990. https://doi.org/10.1542/peds.2022-057990
- Moon RY, Patel KM, McDermott Shaefer SJ. Sudden infant death syndrome in child care settings. *Pediatrics* 2000;106(2):295-300. https://doi.org/10.1542/peds.106.2.295
- Caring for Our Children, Standard 3.1.4.1 Safe Sleep Practices. https://nrckids.org/CFOC/Database/3.1.4.1
- Caring for Our Children, Standard 3.1.4.2 Swaddling. https://nrckids.org/CFOC/Database/3.1.4.2
- 45 CFR 98.41 Health and safety requirements. https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-A/part-98/subpart-E/section-98.41
- NICHD Safe to Sleep. https://safetosleep.nichd.nih.gov/
