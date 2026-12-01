"""Demo presets: realistic parent messages anyone can view, download and run."""

PRESETS = [
    {
        "key": "spanish-tummy",
        "title": "Spanish, tummy sleeper, swaddled",
        "language": "Spanish",
        "what_to_expect": "Higher-risk first week, 3 nap checks, no swaddle in care, note to the parent in Spanish.",
        "parent_text": "Mi bebé Sofía tiene 14 semanas. En casa siempre duerme boca abajo porque así se calma, "
                       "y la envolvemos en una mantita. Empieza en la guardería el lunes.",
    },
    {
        "key": "english-swing",
        "title": "English, back sleeper who naps in a swing",
        "language": "English",
        "what_to_expect": "Standard first week, 2 nap checks, a flag to move the baby from a swing to a flat crib.",
        "parent_text": "Leo is 10 weeks old. He sleeps on his back at night, but most of his naps happen in "
                       "his baby swing because it is the only way he settles. He starts with you on Monday.",
    },
    {
        "key": "hindi-side",
        "title": "Hindi, side sleeper with a pillow",
        "language": "Hindi",
        "what_to_expect": "Higher-risk first week, a bare-crib flag for the pillow, note to the parent in Hindi.",
        "parent_text": "मेरी बेटी आन्या 4 महीने की है। घर पर वह करवट लेकर सोती है और हम उसके पास एक छोटा तकिया "
                       "रखते हैं ताकि वह पलटे नहीं। सोमवार से वह डेकेयर जाएगी।",
    },
    {
        "key": "roller",
        "title": "English, rolls both ways, uses a pacifier",
        "language": "English",
        "what_to_expect": "Standard first week. Placed on the back, may stay where she rolls, and the phone page logs a roll as fine.",
        "parent_text": "Maya is 5 months old. We put her down on her back in a sleep sack and she rolls both ways "
                       "on her own now. She likes her pacifier for naps. First day with you is Monday.",
    },
]


def find(key):
    for p in PRESETS:
        if p["key"] == key:
            return p
    return None
