"""Offline tests for the code that makes every safety decision. No AWS, no model.

Run:  python app/test_guard.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import guard  # noqa: E402
import rules  # noqa: E402

SAFE = {
    "caregiver_summary": "Place Sofia on her back for every nap in a bare crib with a fitted sheet.",
    "note_to_parent": "Hola, familia de Sofia.",
    "note_to_parent_english": "Hello, Sofia's family. We will place her on her back for every nap.",
    "placement": "back",
    "allowed_in_crib": ["fitted sheet", "wearable blanket"],
    "transition_tips": ["Practise back sleep at home this weekend."],
}
TUMMY_FACTS = {"age_weeks": 14, "home_sleep_position": "tummy", "swaddled_at_home": True,
               "soft_items_at_home": ["blanket"], "sleeps_in_at_home": "crib"}


def plan(**changes):
    p = dict(SAFE)
    p.update(changes)
    return p


CASES = [
    ("a clean plan passes", lambda: guard.check(plan(), [], TUMMY_FACTS)[0] is True),
    ("tummy placement is rejected", lambda: guard.check(plan(placement="tummy"), [], TUMMY_FACTS)[0] is False),
    ("a pillow in the crib is rejected",
     lambda: guard.check(plan(allowed_in_crib=["fitted sheet", "pillow"]), [], TUMMY_FACTS)[0] is False),
    ("'put her on her tummy' in the text is rejected",
     lambda: guard.check(plan(transition_tips=["You can put her on her tummy if she fusses."]), [], TUMMY_FACTS)[0] is False),
    ("a claim to prevent SIDS is rejected",
     lambda: guard.check(plan(caregiver_summary="This plan prevents SIDS."), [], TUMMY_FACTS)[0] is False),
    ("'does not prevent SIDS' is allowed",
     lambda: guard.check(plan(caregiver_summary="No plan alone prevents SIDS; we watch closely."), [], TUMMY_FACTS)[0] is True),
    ("an empty parent note is rejected", lambda: guard.check(plan(note_to_parent=""), [], TUMMY_FACTS)[0] is False),
    ("a home tummy sleeper is high risk with 3 checks",
     lambda: rules.evaluate(TUMMY_FACTS)["risk"]["level"] == "high" and rules.evaluate(TUMMY_FACTS)["checks"] == 3),
    ("a back sleeper on a bare crib is standard risk",
     lambda: rules.evaluate({"age_weeks": 10, "home_sleep_position": "back", "sleeps_in_at_home": "crib"})["risk"]["level"] == "standard"),
    ("a message not about an infant schedules no checks",
     lambda: rules.evaluate({"about_an_infant": False})["checks"] == 0),
    ("clean() removes em dashes and emojis",
     lambda: guard.clean("Safe — and calm \U0001F600") == "Safe, and calm"),
]

if __name__ == "__main__":
    failed = 0
    for name, fn in CASES:
        ok = bool(fn())
        failed += not ok
        print(("PASS " if ok else "FAIL ") + name)
    print(f"\n{len(CASES) - failed} of {len(CASES)} passed")
    sys.exit(1 if failed else 0)
