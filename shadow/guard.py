"""PHI guard (round 3). Applied to every string that comes from the INPUT file before it reaches a report or json.
Table-derived text (action_text, molecule names) is not touched.
- e-mail-like tokens and phone-like tokens are dropped;
- digit runs of 6 or more are masked to '[digits]';
- unresolved strings are cut to 60 characters (cut=True).
Names of people cannot be detected; that stays the input contract's job (no PHI in the file)."""
import re

DESCRIPTION = ("on: e-mail-like and phone-like tokens dropped, digit runs of 6+ masked to [digits], "
               "unresolved strings cut to 60 characters")
CUT = 60
_EMAIL = re.compile(r"[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+")
_PHONE = re.compile(r"(?<![\w.])(?:\+|00)?\(?\d[\d\s().-]{6,}\d(?![\w])")
_DIGITS = re.compile(r"\d{6,}")


def clean(text, cut=False):
    s = _EMAIL.sub(" ", str(text))
    s = _PHONE.sub(lambda m: " " if sum(c.isdigit() for c in m.group()) >= 7 else m.group(), s)
    s = _DIGITS.sub("[digits]", s)
    s = " ".join(s.split())
    if cut and len(s) > CUT:
        s = s[:CUT - 3] + "..."
    return s or "[removed]"
