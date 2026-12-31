import re
import unicodedata

_PUNCT = ".,;:!?"


def normalize_key(s):
    text = unicodedata.normalize("NFKC", str(s or "")).lower().strip()
    while True:
        new = text.rstrip().rstrip(_PUNCT).rstrip()
        if new == text:
            break
        text = new
    return re.sub(r"\s+", " ", text)
