# First Day

**Two agents argue. The safe-sleep rules decide.**

A parent describes their baby in their own words, in any language, and First Day turns that into a first-week safe-sleep plan for the child care room, with nap checks the caregiver confirms from a phone.

- Live: https://nf6sfjvxihxwphmqguha4nwmcy0dvdhy.lambda-url.us-west-2.on.aws/

Demo video (92 s): https://youtu.be/ngHBL0nemTM
- Code: https://github.com/usv240/first-day

Built in the 60-minute session at the AWS re:Invent 2026 Builder Loft (Agent Dash, Day 1) by one builder directing parallel Claude Code agents. Every commit is timestamped in the session.

## Why it matters

| Finding | Source |
| --- | --- |
| About 1 in 5 SIDS deaths in the study happened in child care | Moon, Patel, McDermott Shaefer. *Pediatrics* 2000;106(2):295-300. [doi:10.1542/peds.106.2.295](https://doi.org/10.1542/peds.106.2.295) |
| Of those with time in care known, about a third happened in the first week, and half of those on day one | Same study |
| A baby placed in an unaccustomed position, most of all prone, has the highest risk | Same study; [AAP 2022 policy statement](https://doi.org/10.1542/peds.2022-057990) |
| Rooms follow national safe-sleep standards | [Caring for Our Children 3.1.4.1](https://nrckids.org/CFOC/Database/3.1.4.1) and [3.1.4.2](https://nrckids.org/CFOC/Database/3.1.4.2); [NICHD Safe to Sleep](https://safetosleep.nichd.nih.gov/) |
| Federal child care funding requires safe-sleep practices and training | [45 CFR 98.41](https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-A/part-98/subpart-E/section-98.41) |

The key moment is the move from how a baby sleeps at home to how it sleeps in care. A parent usually describes that at drop-off, in a hurry, sometimes in another language. First Day reads that description and puts the plan in place before the first nap.


## Screenshots

| Landing page | What the model read, and the rules decided by code |
| --- | --- |
| ![Landing page](docs/screenshots/1-landing.png) | ![Model read and rules](docs/screenshots/2-model-read-and-rules.png) |
| **The debate, and the note to the parent in Spanish** | **Caregiver nap check on a phone** |
| ![Debate and plan](docs/screenshots/3-debate-and-plan.png) | ![Caregiver phone](docs/screenshots/4-caregiver-phone.png) |

## What makes it unique

- **Two agents debate inside fixed rules.** A Family voice and a Safety reviewer argue how to run the first week. Code decides the rules, so the debate focuses on what helps the family.
- **Code makes every safety decision and cites its source.** A plain Python rule engine applies AAP 2022 and Caring for Our Children, and each rule links to its source.
- **The parent's own sentence is quoted and translated.** Anyone can check exactly what the model read.
- **A code guard checks every plan.** It retries the moderator once with the problems listed, then writes the plan from the rule text.
- **Nap checks are real schedules.** Each one is a one-time EventBridge schedule that calls the Lambda back and deletes itself. Step Functions marks an unanswered check missed and writes the next action.
- **One Lambda function does it all.** The site, the API, the background worker and an MCP server any agent can call.

## How it works

```mermaid
flowchart TD
    P["Parent's words, any language"] --> I["Intake agent: typed facts and quote"]
    I --> R["Rule engine in Python"]
    R --> D["Debate: Family voice and Safety reviewer"]
    D --> M["Moderator agent with lookup_rule tool"]
    M --> G{"Guard in Python"}
    G -- "retry once" --> M
    G -- "passes, or plan from rule text" --> S["Plan saved: DynamoDB and S3"]
    S --> E["EventBridge Scheduler: nap checks"]
    S --> W["Step Functions: watches each check"]
    E --> C["Caregiver confirms on a phone"]
```

1. **Listen.** The intake agent returns typed facts (age, home sleep position, swaddling, rolling, items in the crib, where the baby sleeps) plus the parent's exact sentence and an English gloss.
2. **Decide.** The rule engine applies published guidance and sets the risk level and the number of nap checks.
3. **Argue.** The Family voice and the Safety reviewer debate. The moderator writes the plan and a note to the parent in the parent's language.
4. **Check.** The guard confirms back placement (or a written medical exception), a crib with safe items only, and safe wording. It retries once, then uses a plan written from the rule text.
5. **Act.** EventBridge Scheduler books the nap checks. The caregiver scans a QR code and confirms each one. "On back, face clear" is logged, and anything else gets a written action. Step Functions marks a check missed two minutes after it is due if it is still open.

## Built with

| Service | What it does here |
| --- | --- |
| Strands Agents | Four agents: intake (structured output), Family voice, Safety reviewer, moderator (structured output and a `lookup_rule` tool) |
| Amazon Bedrock | Claude Sonnet 4.6 (US cross-region), with Sonnet 4.6 global and Claude Haiku 4.5 as backup models |
| AWS Lambda + Function URL | One function serves the site, the API, the MCP server and the background worker (async self-invoke) |
| Amazon DynamoDB | Plans saved after every step, check confirmations and API keys |
| Amazon EventBridge Scheduler | One-time schedule per nap check that calls the Lambda back, then deletes itself |
| AWS Step Functions | Waits until two minutes after a check is due, then marks it missed if still open |
| Amazon S3 | A JSON record of every finished plan, downloaded through a short-lived presigned link |
| Amazon CloudWatch | Metrics in the `FirstDay` namespace from one Embedded Metric Format log line per plan |
| AWS X-Ray | Active tracing on every request |
| MCP | Streamable HTTP server at `/mcp` with two tools |

`GET /api/health` on the live site lists the models, services, backups and observability settings.

## Built to stay up

| Area | How |
| --- | --- |
| Model backups | Every agent call runs through a three-model failover chain. Each switch is logged and shown on the plan |
| Safety backup | The guard retries once, then code writes the plan from the rule text |
| Scheduler backup | Any check past its time shows as due when the plan is read |
| Missed checks | A Step Functions execution per check, with Lambda retries |
| Data backups | DynamoDB point-in-time recovery, plus an S3 copy of every plan |
| Observability | CloudWatch metrics (plan latency, intake, debate and guard time, guard attempts, model failovers, high-risk plans), X-Ray traces, and every step timed on screen |
| Scale | Lambda scales per request, DynamoDB is on-demand, and each nap check is its own self-deleting schedule |

## Where it fits next to existing tools

Sleep-check timers, digital nap logs and paper sleep charts record what happens during a nap. First Day starts one step earlier, at enrollment, and then follows the first week. It adds to the log a room already keeps.

| What the room needs | Sleep-check timers and nap logs | First Day adds |
| --- | --- | --- |
| The baby's home routine before the first nap | Staff entry | Read from the parent's own words, with the sentence quoted |
| Families who speak another language | Staff language | Any language in, and a note back in the parent's language |
| The home and care difference research ties to the highest risk | Staff judgment | Flagged by code, with the source linked |
| Extra checks in the first week | A fixed timer | Booked per baby, three for a higher-risk week |
| A check left open | Visible in the log | Marked missed by Step Functions with the next action |
| Connecting to other software | Inside the app | REST API with keys, and an MCP tool any agent can call |

## Try it

- **Site.** Open the live link, pick a preset or type your own, and watch the five steps run.
- **Presets.** Spanish tummy sleeper, English swing napper, Hindi side sleeper with a pillow, English roller with a pacifier. `GET /api/presets` or `GET /presets/<key>.json`.
- **Caregiver phone page.** Scan the QR code on a finished plan to open `/care/<id>` and confirm checks. The demo runs nap checks one minute apart so a full cycle fits in a live demo.
- **API.** Open by design: anyone can try it in one click, and API keys are self-serve on the site (Developers section). Each `/v1` call is counted against its key.

```bash
URL=https://nf6sfjvxihxwphmqguha4nwmcy0dvdhy.lambda-url.us-west-2.on.aws
KEY=$(curl -s -X POST "$URL/api/keys" -d '{"name":"me"}' | python -c "import sys,json;print(json.load(sys.stdin)['api_key'])")
curl -X POST "$URL/v1/plan" -H "x-api-key: $KEY" -H "content-type: application/json" \
  -d '{"parent_text": "My son Leo is 10 weeks old and sleeps on his side at home."}'
curl "$URL/v1/plan/<id>" -H "x-api-key: $KEY"
```

- **MCP.** Add First Day to Claude Code, Kiro or a Strands agent. Tools: `first_day_plan` (the full pipeline, about 25 seconds) and `first_day_rules` (rule text, instant).

```json
{ "mcpServers": { "first-day": { "type": "http", "url": "https://nf6sfjvxihxwphmqguha4nwmcy0dvdhy.lambda-url.us-west-2.on.aws/mcp" } } }
```

## Reuse this pattern

The pattern is: the model listens, code decides, agents explain, a schedule follows up. Point it at any handover with a known risk window by changing two files:

- `app/rules.py`: the rules, their sources and the number of follow-up checks
- `app/agents.py`: the facts schema and the two debate positions

Examples:

1. A medication handover between hospital shifts.
2. A new worker's first week on a construction site.
3. A dog's first night at a boarding kennel.

State licensing rules fit the same way, as one more rules file.

## Run it yourself

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), and AWS credentials with Bedrock access to Claude Sonnet 4.6 in us-west-2.

```bash
python infra/deploy.py      # creates the table, roles, state machine, bucket and Lambda, then prints the URL
python app/smoke.py         # runs the full agent pipeline locally against Bedrock
```

## Testing

- `python app/test_guard.py` runs 11 offline checks of the guard and rule engine. No AWS and no model needed.
- `python app/smoke.py` runs a Spanish parent message through all four agents, the rule engine and the guard, then prints the plan.
- Open the site with `?mock=1` to see the full interface with a recorded plan and no backend.

## References

- Moon RY, Carlin RF, Hand I. Sleep-Related Infant Deaths: Updated 2022 Recommendations. *Pediatrics* 2022;150(1):e2022057990. https://doi.org/10.1542/peds.2022-057990
- Moon RY, Patel KM, McDermott Shaefer SJ. Sudden infant death syndrome in child care settings. *Pediatrics* 2000;106(2):295-300. https://doi.org/10.1542/peds.106.2.295
- Caring for Our Children, Standard 3.1.4.1 Safe Sleep Practices. https://nrckids.org/CFOC/Database/3.1.4.1
- Caring for Our Children, Standard 3.1.4.2 Swaddling. https://nrckids.org/CFOC/Database/3.1.4.2
- 45 CFR 98.41 Health and safety requirements. https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-A/part-98/subpart-E/section-98.41
- NICHD Safe to Sleep. https://safetosleep.nichd.nih.gov/
