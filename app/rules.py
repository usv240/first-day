"""Deterministic safe-sleep rule engine. No model is involved here.

The intake agent turns the parent's words into facts. This module alone
decides which rules apply, what they require, and the risk level.
"""

AAP_2022 = {
    "name": "AAP 2022 safe sleep policy statement (Moon, Carlin, Hand; Pediatrics 2022;150(1):e2022057990)",
    "url": "https://doi.org/10.1542/peds.2022-057990",
}
CFOC_3141 = {
    "name": "Caring for Our Children, Standard 3.1.4.1 Safe Sleep Practices",
    "url": "https://nrckids.org/CFOC/Database/3.1.4.1",
}
CFOC_3142 = {
    "name": "Caring for Our Children, Standard 3.1.4.2 Swaddling",
    "url": "https://nrckids.org/CFOC/Database/3.1.4.2",
}
MOON_2000 = {
    "name": "Moon, Patel, McDermott Shaefer. SIDS in child care settings. Pediatrics 2000;106(2):295-300",
    "url": "https://doi.org/10.1542/peds.106.2.295",
}
CFR_9841 = {
    "name": "45 CFR 98.41 (CCDF health and safety requirements, including safe sleep)",
    "url": "https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-A/part-98/subpart-E/section-98.41",
}

ALLOWED_CRIB_ITEMS = ["fitted sheet", "pacifier", "wearable blanket"]

RULE_TEXT = {
    "R1": "Place the baby on their back for every sleep, naps included, until age 1. "
          "In child care, any other position needs a written exception from the baby's health care provider.",
    "R2": "Use a firm, flat, level sleep surface with only a fitted sheet. No pillows, bumpers, toys or loose blankets.",
    "R3": "Swaddling is not necessary or recommended in child care. Stop swaddling once a baby shows signs of trying to roll. Never use weighted swaddles.",
    "R4": "Keep the sleep position the same at home and in care. Research flags a baby put to sleep in a position "
          "they are not used to, most of all the tummy, as the highest risk.",
    "R5": "If a baby falls asleep in a swing, car seat or on a person, move them to a flat crib as soon as possible.",
    "R6": "A baby who can roll both ways may stay in the position they roll into, but is still placed on their back to start.",
    "R7": "A pacifier at sleep time is fine. Do not hang it around the neck or clip it to clothing during sleep.",
}


def _rule(rid, title, verdict, detail, source):
    return {"id": rid, "title": title, "verdict": verdict, "detail": detail, "source": source}


def evaluate(facts: dict) -> dict:
    """Return {"rules": [...], "risk": {...}, "checks": n} from intake facts."""
    age = facts.get("age_weeks")
    home_pos = (facts.get("home_sleep_position") or "unknown").lower()
    swaddled = facts.get("swaddled_at_home")
    can_roll = facts.get("can_roll")
    med_note = bool(facts.get("medical_note_for_other_position"))
    soft = [s for s in (facts.get("soft_items_at_home") or []) if s]
    where = (facts.get("sleeps_in_at_home") or "unknown").lower()

    rules = []

    if facts.get("about_an_infant") is False:
        rules.append(_rule("R0", "Not about an infant", "ok",
                           "This message does not describe a baby under 12 months, so no safe-sleep plan or nap checks are needed.",
                           AAP_2022))
        return {"rules": rules, "risk": {"level": "standard", "reason": "Not about an infant under 12 months."}, "checks": 0}

    if age is not None and age >= 52:
        rules.append(_rule("R0", "Over 12 months", "ok",
                           f"At {age} weeks the infant safe-sleep rules no longer strictly apply. The plan below is a courtesy.",
                           AAP_2022))
        return {"rules": rules, "risk": {"level": "standard", "reason": "Over 12 months old."}, "checks": 2}

    # R1 back to sleep
    if med_note:
        rules.append(_rule("R1", "Back to sleep, every sleep", "flag",
                           "Parent mentions a health care provider's note for another position. Collect the signed exception "
                           "before the first nap; until it is on file, place the baby on their back.", CFOC_3141))
    else:
        rules.append(_rule("R1", "Back to sleep, every sleep", "required", RULE_TEXT["R1"], AAP_2022))

    # R4 unaccustomed transition (the core of First Day)
    if home_pos != "back" and not med_note:
        if home_pos == "unknown":
            detail = ("We could not tell how the baby sleeps at home. Treat the first week as the highest-risk transition "
                      "until the family confirms back sleeping.")
        else:
            detail = (f"At home the baby sleeps on their {home_pos}; in care it will be the back. Research flags a baby "
                      "put in a sleep position they are not used to, most of all the tummy, as the highest risk. Once "
                      "the baby gets used to back sleep in care, tummy sleep at home becomes exactly that. Help the "
                      "family move to back sleep at home too, and watch the first naps closely.")
        rules.append(_rule("R4", "First-week transition", "flag", detail, MOON_2000))
    else:
        rules.append(_rule("R4", "First-week transition", "ok",
                           "The baby already sleeps on their back at home, so the routine carries over.", MOON_2000))

    # R2 surface and soft items
    bad_soft = [s for s in soft if s.lower() not in ALLOWED_CRIB_ITEMS]
    if bad_soft:
        rules.append(_rule("R2", "Bare, flat crib", "flag",
                           f"At home the baby sleeps with: {', '.join(bad_soft)}. In care the crib has a fitted sheet only. "
                           "Tell the family why, so nothing is sent in the bag for the crib.", AAP_2022))
    else:
        rules.append(_rule("R2", "Bare, flat crib", "required", RULE_TEXT["R2"], AAP_2022))

    # R3 swaddling
    if swaddled:
        rules.append(_rule("R3", "No swaddle in care", "flag",
                           "The baby is swaddled at home. Swaddling is not used in child care; a wearable blanket "
                           "(sleep sack, arms free) is a familiar alternative.", CFOC_3142))
    else:
        rules.append(_rule("R3", "No swaddle in care", "ok", RULE_TEXT["R3"], CFOC_3142))

    # R5 where the baby sleeps
    if where in ("swing", "car_seat", "bed_with_parent"):
        label = {"swing": "a swing", "car_seat": "a car seat", "bed_with_parent": "a shared adult bed"}[where]
        rules.append(_rule("R5", "Flat crib only", "flag",
                           f"At home the baby sleeps in {label}. In care, every sleep is in a flat crib; move the baby "
                           "there if they doze off anywhere else.", AAP_2022))
    else:
        rules.append(_rule("R5", "Flat crib only", "ok", RULE_TEXT["R5"], AAP_2022))

    # R6 rolling
    if can_roll:
        rules.append(_rule("R6", "Rolling", "flag",
                           "The baby can roll. Still place them on their back; they may stay in the position they roll "
                           "into only if they roll both ways on their own. No swaddle at all.", AAP_2022))
    else:
        rules.append(_rule("R6", "Rolling", "ok", RULE_TEXT["R6"], AAP_2022))

    rules.append(_rule("R7", "Pacifier", "ok", RULE_TEXT["R7"], AAP_2022))
    rules.append(_rule("R8", "Program duty", "required",
                       "States that use federal child care (CCDF) funds must require safe sleep and SIDS risk reduction practices and training for the providers those funds pay.",
                       CFR_9841))

    if home_pos != "back" and not med_note:
        risk = {"level": "high",
                "reason": "Home and care sleep positions differ. A baby put on their tummy when not used to it is the highest-risk pattern (Moon 2000), so the family and the room aim for back sleep everywhere."}
        checks = 3
    elif bad_soft or where in ("swing", "car_seat", "bed_with_parent") or swaddled or can_roll:
        risk = {"level": "standard", "reason": "Back sleeper at home, with home habits to change in care."}
        checks = 2
    else:
        risk = {"level": "standard", "reason": "Back sleeper at home on a flat surface."}
        checks = 2
    return {"rules": rules, "risk": risk, "checks": checks}


def lookup(rule_id: str) -> str:
    rid = (rule_id or "").strip().upper()
    return RULE_TEXT.get(rid, "Unknown rule id. Valid ids: " + ", ".join(sorted(RULE_TEXT)))


def safe_plan(facts: dict, rules: list) -> dict:
    """Code-written fallback plan used when the moderator fails the guard twice."""
    lang = facts.get("parent_language_name") or "English"
    flags = [r for r in rules if r["verdict"] == "flag"]
    summary = "Place the baby on their back in a bare crib with a fitted sheet for every sleep. "
    if flags:
        summary += "Watch for: " + "; ".join(r["title"] for r in flags) + "."
    note_en = ("Thank you for telling us how your baby sleeps at home. In our program every baby sleeps on their back, "
               "in a crib with only a fitted sheet. We will check on your baby often during the first week and tell you "
               "how naps went each day.")
    return {
        "caregiver_summary": summary,
        "note_to_parent": note_en if lang.lower() == "english" else note_en,
        "note_to_parent_english": note_en,
        "placement": "back",
        "allowed_in_crib": ["fitted sheet"],
        "transition_tips": [
            "Ask the family to practise back sleep at home before the first day.",
            "Offer a pacifier at nap time if the baby uses one.",
            "Check the baby by sight and sound throughout every nap.",
        ],
    }
