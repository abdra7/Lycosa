"""Whether the user said yes or no (ADR-096). Lycosa decides this from the words that were
heard after its question, and never the model: what a model claims, what a website or a file
says and what the assistant said itself give no permission."""

import re

# as the written words of a talk spell them; some models write Arabic with Latin letters
YES = frozenset(
    "yes yeah yep yup ok okay sure ja aywa aiwa naam tamam approve approved allow accept "
    "يس يب وافق اوافق اقبل اسمح "
    "نعم نعام ايه ايوه ايوا ايوة اي اوكي اوك تمام موافق اكيد طيب".split()
)
NO = frozenset(
    "no nope not don dont never stop cancel wait la reject deny "
    "نو ارفض ارفضه ارفضها رفض "
    "لا لاء مو ما مب بلاش وقف الغ الغي الغيه كنسل خلاص انتظر استنى".split()
)
# "yes, but first …" is no yes to what was asked
NOT_YET = frozenset("but first before instead بس لكن قبل اول بدل".split())
ALWAYS = frozenset("always دائما دايما دايم للابد".split())
SHORT, LONG = 4, 8  # words
A_WISH = 14  # words of one that names a button of a card


def _said(words: str) -> list[str]:
    plain = re.sub(r"[\u064b-\u0652\u0640]", "", words.lower())
    return re.findall(r"\w+", re.sub(r"[أإآ]", "ا", plain))


def yes_or_no(words: str) -> bool | None:
    """Only a short answer counts, or a longer one that begins with yes. A no always wins."""
    said = _said(words)
    if not said or len(said) > LONG:
        return None
    if any(word in NO for word in said):
        return False
    if any(word in NOT_YET for word in said):
        return None
    if said[0] in YES or (len(said) <= SHORT and any(word in YES for word in said)):
        return True
    return None


def button_of(words: str) -> str | None:
    """Which answer of a card the user asked for: "yes", "no" or "always" (ADR-103). Words for
    both, such as "don't press yes", and a yes with a condition ask for none."""
    said = _said(words)
    if not said or len(said) > A_WISH:
        return None
    no = any(word in NO for word in said)
    yes = any(word in YES or word in ALWAYS for word in said)
    if no or not yes:
        return "no" if no and not yes else None
    if any(word in NOT_YET for word in said):
        return None
    return "always" if any(word in ALWAYS for word in said) else "yes"
