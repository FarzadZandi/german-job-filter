"""Small German text helpers: umlaut folding, words that keep compound parts apart, a light stemmer."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_SPACES = str.maketrans({" ": " ", " ": " ", " ": " ", " ": " ", "\t": " "})
_QUOTES = str.maketrans({"„": '"', "“": '"', "”": '"', "‚": "'", "‘": "'", "’": "'", "»": '"', "«": '"'})
TOKEN = re.compile(r"[^\W_][\w+#]*", re.UNICODE)
_SUFFIXES = ("innen", "ern", "em", "en", "er", "es", "e", "n", "s")


def clean(text: object) -> str:
    """NFC, plain spaces and quotes, no doubled whitespace: the form every rule reads."""
    value = unicodedata.normalize("NFC", str(text or "")).translate(_SPACES).translate(_QUOTES)
    return re.sub(r"[ ]{2,}", " ", value)


def fold(text: object) -> str:
    """Case and umlauts folded: "Universität" -> "universitaet"."""
    return clean(text).casefold().translate(_FOLD)


def stem(word: str) -> str:
    """Light stem of a folded word: one common German ending removed, at least four letters kept."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


@dataclass(frozen=True)
class Token:
    text: str      # as written
    folded: str    # case and umlauts folded
    stem: str      # folded and stemmed
    start: int
    end: int


def tokens(text: str) -> list[Token]:
    found = []
    for match in TOKEN.finditer(text):
        folded = match.group(0).casefold().translate(_FOLD)
        found.append(Token(match.group(0), folded, stem(folded), match.start(), match.end()))
    return found
