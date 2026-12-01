"""Strands agents: intake, Family voice, Safety reviewer, Moderator."""
import json
import os
from typing import List, Literal, Optional

from pydantic import BaseModel, Field
from strands import Agent, tool
from strands.models import BedrockModel

import rules as rule_engine

REGION = os.environ.get("AWS_REGION", "us-west-2")
MODEL_ID = os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-4-6")
FAST_MODEL_ID = os.environ.get("FAST_MODEL_ID", MODEL_ID)


BACKUP_MODEL_IDS = [m for m in os.environ.get(
    "BACKUP_MODEL_IDS", "global.anthropic.claude-sonnet-4-6,us.anthropic.claude-haiku-4-5-20251001-v1:0").split(",") if m]

# Every model call goes through _with_backup: if the primary model is throttled or unavailable, the same agent
# reruns on the next model in the chain. Each switch is recorded so the UI and logs can show it.
FAILOVERS = []


def _model(mid):
    return BedrockModel(model_id=mid, region_name=REGION, temperature=0.3)


def _with_backup(make_and_run, primary):
    chain = [primary] + [m for m in BACKUP_MODEL_IDS if m != primary]
    last = None
    for i, mid in enumerate(chain):
        try:
            return make_and_run(mid)
        except Exception as e:  # throttling, access, timeout: try the next model
            last = e
            if i + 1 < len(chain):
                FAILOVERS.append({"from": mid, "to": chain[i + 1], "reason": type(e).__name__})
                print(json.dumps({"event": "model_failover", "from": mid, "to": chain[i + 1], "reason": str(e)[:200]}))
    raise last


class InfantFacts(BaseModel):
    about_an_infant: bool = Field(True, description="False if the message is not about a baby under 12 months old")
    baby_name: Optional[str] = Field(None, description="Baby's first name if given, else null")
    age_weeks: Optional[int] = Field(None, description="Age in weeks. Convert months to weeks (1 month = 4.3 weeks). Null if unknown")
    home_sleep_position: Literal["back", "side", "tummy", "unknown"] = Field(
        description="How the baby is usually placed to sleep at home")
    swaddled_at_home: Optional[bool] = Field(None, description="True if wrapped or swaddled for sleep at home")
    can_roll: Optional[bool] = Field(None, description="True if the parent says the baby rolls over")
    medical_note_for_other_position: bool = Field(
        False, description="True only if a doctor or health care provider told them to use a non-back position")
    soft_items_at_home: List[str] = Field(default_factory=list,
                                          description="Items in the sleep space at home, in English, lowercase: blanket, pillow, bumper, stuffed toy, wearable blanket, pacifier")
    sleeps_in_at_home: Literal["crib", "bassinet", "bed_with_parent", "swing", "car_seat", "unknown"] = "unknown"
    parent_language: str = Field(description="ISO 639-1 code of the language the parent wrote in")
    parent_language_name: str = Field(description="English name of that language")
    parent_quote: str = Field(description="Verbatim sentence from the parent that tells how the baby sleeps at home")
    english_gloss: str = Field(description="English translation of parent_quote")


class Conclusion(BaseModel):
    caregiver_summary: str = Field(description="English, 2 to 4 sentences for the caregiver")
    note_to_parent: str = Field(description="Warm note to the parent, written in the parent's own language")
    note_to_parent_english: str = Field(description="English translation of note_to_parent")
    placement: Literal["back", "side", "tummy"] = Field(description="Position the baby is placed in to sleep in care")
    allowed_in_crib: List[str] = Field(description="Items allowed in the crib, lowercase English")
    transition_tips: List[str] = Field(description="3 to 5 short practical tips for the first week")


INTAKE_PROMPT = (
    "You read a parent's message about their baby, in any language, and extract facts only. "
    "Do not give advice. Do not guess: use 'unknown' or null when the parent did not say. "
    "Quote the parent's own sentence about sleep position verbatim in their language."
)

FIXED = ("The safe-sleep rules below were decided by code and are fixed. They are not up for debate. "
         "Argue only about how to carry them out in the first week and how to talk with the family.")

ADVOCATE_PROMPT = (
    "You are the Family voice in a short debate inside a child care program. You speak for the parent and the baby's "
    "comfort: continuity with the home routine, the parent's trust, culture and language, a gentle first week. "
    + FIXED + " Reply in 2 to 4 short plain sentences in English. No lists, no headings, no emojis, no em dashes."
)

SAFETY_PROMPT = (
    "You are the Safety reviewer in a short debate inside a child care program. You speak for the safe-sleep rules "
    "and the research that the first days in care are the riskiest. Respond to the Family voice directly. "
    + FIXED + " Reply in 2 to 4 short plain sentences in English. No lists, no headings. Never claim anything prevents SIDS; say it lowers risk. No emojis, no em dashes."
)

MODERATOR_PROMPT = (
    "You are the Moderator. You read a debate between the Family voice and the Safety reviewer and write the "
    "first-week plan that keeps every fixed rule and takes the family's concerns seriously. Use the lookup_rule tool "
    "to read any rule you cite. The note to the parent is warm, plain, non-judgmental and written in the parent's own "
    "language. Placement is 'back' unless a health care provider's written exception exists. Allowed crib items come "
    "only from: fitted sheet, pacifier, wearable blanket. Never claim to prevent SIDS. No emojis, no em dashes."
)


@tool
def lookup_rule(rule_id: str) -> str:
    """Return the exact text of a safe-sleep rule by id (R1 to R7).

    Args:
        rule_id: Rule id such as "R1".
    """
    return rule_engine.lookup(rule_id)


def run_intake(parent_text: str) -> dict:
    def go(mid):
        agent = Agent(model=_model(mid), system_prompt=INTAKE_PROMPT, callback_handler=None, name="intake")
        res = agent(f"Parent's message:\n<<<\n{parent_text}\n>>>", structured_output_model=InfantFacts)
        return res.structured_output.model_dump()
    return _with_backup(go, MODEL_ID)


def _brief(facts: dict, rules: list) -> str:
    lines = [f"- {r['id']} {r['title']} [{r['verdict']}]: {r['detail']}" for r in rules]
    return ("Facts from the parent (JSON):\n" + json.dumps(facts, ensure_ascii=False) +
            "\n\nFixed rules decided by code:\n" + "\n".join(lines))


def run_debate(facts: dict, rules: list) -> list:
    brief = _brief(facts, rules)
    a1 = _with_backup(lambda mid: str(Agent(model=_model(mid), system_prompt=ADVOCATE_PROMPT, callback_handler=None,
                                             name="family_voice")(brief + "\n\nOpen the debate.")).strip(), FAST_MODEL_ID)
    s1 = _with_backup(lambda mid: str(Agent(model=_model(mid), system_prompt=SAFETY_PROMPT, callback_handler=None,
                                             name="safety_reviewer")(brief + f"\n\nThe Family voice said:\n{a1}\n\nRespond.")).strip(),
                      FAST_MODEL_ID)
    return [
        {"speaker": "advocate", "name": "Family voice", "text": a1},
        {"speaker": "safety", "name": "Safety reviewer", "text": s1},
    ]


def run_moderator(facts: dict, rules: list, debate: list, problems: Optional[list] = None) -> dict:
    transcript = "\n".join(f"{d['name']}: {d['text']}" for d in debate)
    prompt = _brief(facts, rules) + f"\n\nDebate:\n{transcript}\n\nWrite the plan."
    if problems:
        prompt += "\n\nYour previous plan was rejected by the code guard for these problems. Fix all of them:\n- " + "\n- ".join(problems)
    def go(mid):
        agent = Agent(model=_model(mid), system_prompt=MODERATOR_PROMPT, tools=[lookup_rule],
                      callback_handler=None, name="moderator")
        return agent(prompt, structured_output_model=Conclusion).structured_output.model_dump()
    return _with_backup(go, MODEL_ID)
