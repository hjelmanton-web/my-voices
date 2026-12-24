"""Find regional vocabulary, expressions and sentence patterns in a transcript.

Only the matched marker is kept; the transcript itself is discarded by the caller.
"""

from __future__ import annotations

import re

from .evidence import Observation
from .places import load_markers


class LexicalAnalyzer:
    def __init__(self) -> None:
        self._markers: dict[str, list[tuple[re.Pattern[str], dict, str]]] = {}
        for language, entries in load_markers().items():
            compiled = []
            for number, entry in enumerate(entries):
                if entry.get("regex"):
                    source = "|".join(f"(?:{m})" for m in entry["match"])
                else:
                    # Longest first, so "moin moin" is reported rather than "moin".
                    phrases = sorted(entry["match"], key=len, reverse=True)
                    source = r"(?<!\w)(?:" + "|".join(map(re.escape, phrases)) + r")(?!\w)"
                compiled.append((re.compile(source), entry, f"{language}:{number}"))
            self._markers[language] = compiled

    def analyze(self, text: str, language: str) -> list[Observation]:
        text = normalize(text)
        found = []
        for pattern, entry, key in self._markers.get(language, []):
            for phrase in sorted({m.group(0) for m in pattern.finditer(text)}):
                note = entry.get("note")
                if not note:
                    shown = f"“{phrase}”"
                else:
                    shown = note if f"“{phrase}”" in note else f"“{phrase}” – {note}"
                # Different words of one marker group share a key prefix but count separately.
                found.append(
                    Observation(f"{key}:{phrase}", entry["kind"], shown, tuple(entry["places"].items()))
                )
        return found


def normalize(text: str) -> str:
    """Lower-case, straighten apostrophes, and replace punctuation so phrases match across it."""
    text = text.lower().replace("’", "'").replace("‘", "'")
    text = re.sub(r"[^\w\s'\-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()
