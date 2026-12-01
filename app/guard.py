"""Code check on the moderator's conclusion. The model's words reach the
caregiver only after this passes."""
import re

from rules import ALLOWED_CRIB_ITEMS

# Phrases that would recommend an unsafe placement or crib item.
UNSAFE_PATTERNS = [
    r"\b(place|put|lay|let)\b[^.]{0,40}\b(on (their|her|his|the) (tummy|stomach|side))",
    r"\b(tummy|stomach|side)[- ]sleep(ing)?\b[^.]{0,30}\b(is fine|is okay|is ok|allowed|can continue)",
    r"\b(pillow|bumper|stuffed (toy|animal)|weighted (swaddle|blanket|sleep sack))s?\b[^.]{0,30}\b(is fine|allowed|can|may)\b",
]
NEGATION = re.compile(r"\b(not|no|nothing|never|cannot|can't|won't)\b")
SIDS_CLAIM = re.compile(r"(\w+\W+){0,3}prevents? sids")


def check(conclusion: dict, rules: list, facts: dict) -> tuple:
    problems = []
    med_note = bool(facts.get("medical_note_for_other_position"))
    placement = (conclusion.get("placement") or "").strip().lower()
    if placement != "back" and not med_note:
        problems.append(f"placement must be 'back', got '{placement}'")
    for item in conclusion.get("allowed_in_crib") or []:
        if item.strip().lower() not in ALLOWED_CRIB_ITEMS:
            problems.append(f"crib item not allowed: '{item}'. Allowed: {', '.join(ALLOWED_CRIB_ITEMS)}")
    text = " ".join([
        conclusion.get("caregiver_summary") or "",
        conclusion.get("note_to_parent_english") or "",
        " ".join(conclusion.get("transition_tips") or []),
    ]).lower()
    for pat in UNSAFE_PATTERNS:
        m = re.search(pat, text)
        if m:
            problems.append(f"text recommends something unsafe: '{m.group(0)}'")
    for m in SIDS_CLAIM.finditer(text):
        if not NEGATION.search(m.group(0)):
            problems.append("must not claim to prevent SIDS")
            break
    if not (conclusion.get("note_to_parent") or "").strip():
        problems.append("note_to_parent is empty")
    return (not problems, problems)


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def clean(value):
    """Strip emojis and replace em/en dashes in model text (house style)."""
    if isinstance(value, str):
        v = _EMOJI.sub("", value)
        v = v.replace(" — ", ", ").replace("—", ", ").replace(" – ", " to ").replace("–", " to ")
        return re.sub(r"[ \t]+\n", "\n", v).strip()
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    return value
