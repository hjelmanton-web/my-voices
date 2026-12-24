"""Compare what was said (phonemes) with what was meant (words).

Each rule looks at words where varieties of a language are known to differ, and counts which
variant was used. One word proves nothing - the phoneme model makes mistakes and speakers vary -
so counts are accumulated over the whole session and a finding is only reported when a variant
is used consistently.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from ..speech import Phone, Word
from .evidence import Observation

EDGE = 0.04  # seconds of tolerance around Whisper's word boundaries

R_CONSONANTS = ("ɹ", "r", "ɾ", "ʁ", "ʀ", "ɻ", "ɽ", "χ", "ɣ", "x")
VOWELS = frozenset("aeiouyæɐɑɒɔəɚɛɜɝɨɪʉʊʌøœᵻɯɵä")


def is_vowel(symbol: str) -> bool:
    return bool(symbol) and symbol[0] in VOWELS


@dataclass(frozen=True)
class Outcome:
    """A variant that is reported once it makes up at least `share` of the counted words."""

    variant: str
    share: float
    text: str
    places: dict[str, float]


@dataclass(frozen=True)
class Rule:
    name: str
    language: str
    classify: Callable[[str, list[str], str], str | None]
    """(word, its phonemes, following word) -> variant, or None if the word says nothing."""
    minimum: int
    outcomes: tuple[Outcome, ...]


# --- English ---------------------------------------------------------------------------------

_CODA_R = re.compile(r"[aeiouy]r(?:e|es|ed|s)?$|[aeiou]r[bcdfgklmnpstvz]")
_CODA_R_SKIP = {"are", "were", "or", "for", "your", "their", "there", "our"}  # usually reduced


def _coda_r(word: str, phones: list[str], following: str) -> str | None:
    if word in _CODA_R_SKIP or not _CODA_R.search(word) or re.search(r"r[aeiouy]", word.rstrip("eds")):
        return None
    if word.endswith(("r", "re")) and following[:1] in tuple("aeiou"):
        return None  # linking r: everyone may pronounce it here
    if len(phones) < 2:
        return None
    return "kept" if any("ɹ" in p or "ɚ" in p or "ɝ" in p or p in ("r", "ɻ") for p in phones[1:]) else "dropped"


def _voiceless_th(word: str, phones: list[str], _following: str) -> str | None:
    if not re.match(r"(think|thought|thing|three|thank|thousand|thirt|third|through|theory|threw|throw)", word):
        return None
    if not phones:
        return None
    first = phones[0]
    if first.startswith(("θ", "ð")):
        return "th"
    if first.startswith("f"):
        return "f"
    if first.startswith(("s", "ts", "z", "ʃ")):
        return "s"
    if first.startswith(("t", "d")):
        return "t"
    return None


def _initial_w(word: str, phones: list[str], _following: str) -> str | None:
    if not re.match(r"w(?!r|ho)", word) or not phones or word in ("would", "was", "will"):
        return None
    if phones[0].startswith("w"):
        return "w"
    return "v" if phones[0].startswith(("v", "ʋ")) else None


def _between_vowels_t(word: str, phones: list[str], _following: str) -> str | None:
    if word not in _FLAP_WORDS:
        return None
    if any(p.startswith(("ɾ", "d")) for p in phones[1:]):
        return "tap"
    return "t" if any(p.startswith(("t", "ʔ")) for p in phones[1:]) else None


_FLAP_WORDS = frozenset(
    "water better little city getting pretty matter matters later letter letters bottle putting sitting "
    "beautiful whatever computer daughter started party forty thirty twenty".split()
) - {"started", "twenty"}


def _bath_vowel(word: str, phones: list[str], _following: str) -> str | None:
    if word not in _BATH_WORDS:
        return None
    vowel = next((p for p in phones if is_vowel(p)), "")
    if vowel.startswith(("ɑː", "ɒ", "ɑ")) and "ɹ" not in vowel:
        return "broad"
    return "short" if vowel.startswith(("æ", "a", "ɛ")) else None


_BATH_WORDS = frozenset(
    "ask asked asking after afternoon last past fast class glass grass pass passed bath path half laugh "
    "laughed staff rather master example".split()
)


def _goat_vowel(word: str, phones: list[str], _following: str) -> str | None:
    if word not in _GOAT_WORDS:
        return None
    vowel = next((p for p in phones if is_vowel(p)), "")
    if vowel.startswith(("oʊ", "əʊ", "ou")):
        return "gliding"
    return "pure" if vowel.startswith(("oː", "ɔː", "o")) else None


_GOAT_WORDS = frozenset(
    "home know go goes no so boat road close phone those both most alone stone hope show snow own over open "
    "cold old told only slow".split()
)


def _r_quality(word: str, phones: list[str], _following: str) -> str | None:
    if not re.match(r"r[aeiouy]", word) or not phones:
        return None
    first = phones[0]
    if first.startswith(("ʁ", "ʀ", "χ", "ɣ")):
        return "uvular"
    if first.startswith(("r", "ɾ")):
        return "trill"
    return "approximant" if first.startswith("ɹ") else None


# --- Swedish ---------------------------------------------------------------------------------


def _sv_r(word: str, phones: list[str], _following: str) -> str | None:
    if not re.match(r"r[aeiouyåäö]", word) or not phones:
        return None
    if phones[0].startswith(("ʁ", "ʀ", "χ", "ɣ", "x")):
        return "uvular"
    return "front" if phones[0].startswith(("r", "ɾ", "ɹ", "ʐ", "ʒ")) else None


# --- Spanish ---------------------------------------------------------------------------------


def _es_theta(word: str, phones: list[str], _following: str) -> str | None:
    if not re.search(r"z|c[eiéí]", word) or "s" in word:
        return None
    if any(p.startswith(("θ", "ð̞")) for p in phones):
        return "theta"
    return "s" if any(p.startswith("s") for p in phones) else None


def _es_ll(word: str, phones: list[str], _following: str) -> str | None:
    if not re.match(r"(ll|y[aeiouáéíóú])", word) or not phones:
        return None
    if phones[0].startswith(("ʃ", "ʒ")):
        return "sh"
    return "y" if phones[0].startswith(("ʝ", "j", "ʎ", "dʒ", "ɟ", "i")) else None


# --- Portuguese and German --------------------------------------------------------------------


def _pt_ti(word: str, phones: list[str], _following: str) -> str | None:
    if not re.search(r"^(ti|di)|(te|de)$", word) or len(word) < 3:
        return None
    if any(p.startswith(("tʃ", "dʒ")) for p in phones):
        return "affricate"
    return "stop" if any(p[0] in "td" for p in phones) else None


def _de_ig(word: str, phones: list[str], _following: str) -> str | None:
    if not word.endswith("ig") or len(word) < 5 or not phones:
        return None
    last = phones[-1]
    if last.startswith(("ç", "ɕ", "ʃ", "x")):
        return "ich"
    return "ik" if last.startswith(("k", "ɡ", "g")) else None


# The English shares and ratios were set after listening to 188 British and Irish readers (OpenSLR 83,
# VCTK) and 55 EdAcc speakers. What the recogniser got wrong there matters as much as the accents:
#   - r after vowels is noisy. Three quarters "kept" occurred for 57% of Irish, 25% of Scottish and 6% of
#     southern English readers; mostly "dropped" was as common in Scotland as in England.
#   - It writes s for th in "think" even for southern English readers, so that is not a rule.
#   - It writes the same vowel for a northern and a southern "cup", so that is not a rule either.
RULES: tuple[Rule, ...] = (
    Rule("coda_r", "en", _coda_r, 12, (
        Outcome("kept", 0.75, "pronounces r after vowels (“car”, “hard”)",
                {"US": 2.2, "CA": 2.2, "IE": 2.2, "GB/Scotland": 2.2, "GB/Northern Ireland": 2.2}),
        Outcome("dropped", 0.8, "drops r after vowels (“car” → “cah”)",
                {"GB/Southern England": 1.4, "GB/Midlands": 1.4, "GB/Northern England": 1.4, "GB/Wales": 1.4,
                 "AU": 1.4, "NZ": 1.4, "ZA": 1.4, "NG": 1.4, "JM": 1.4, "US": 0.7, "CA": 0.7, "IE": 0.7}),
    )),
    Rule("th", "en", _voiceless_th, 5, (
        Outcome("t", 0.6, "says “think” closer to “tink”",
                {"IE": 2.0, "IN": 2.0, "PK": 2.0, "LK": 2.0, "PH": 2.0, "NG": 2.0, "JM": 2.0, "SG": 1.6, "MY": 1.6}),
        Outcome("f", 0.6, "says “think” closer to “fink”",
                {"GB/Southern England": 2.2, "GB/Midlands": 1.5}),
    )),
    Rule("w", "en", _initial_w, 8, (
        Outcome("v", 0.4, "says w closer to v (“well” → “vell”)",
                {"DE": 2.0, "AT": 2.0, "PL": 1.8, "CZ": 1.8, "SK": 1.8, "HU": 1.8, "IN": 1.8, "HR": 1.6, "SE": 1.3}),
    )),
    Rule("tap", "en", _between_vowels_t, 5, (
        Outcome("tap", 0.75, "taps t between vowels (“water” → “wadder”)", {"US": 2.0, "CA": 2.0, "AU": 1.7, "NZ": 1.5}),
        Outcome("t", 0.75, "keeps a clear t between vowels (“water”)", {"US": 0.6, "CA": 0.6, "AU": 0.8}),
    )),
    Rule("bath", "en", _bath_vowel, 5, (
        Outcome("broad", 0.75, "long “ah” in words like “ask” and “last”",
                {"GB/Southern England": 3.0, "GB/Wales": 2.0, "GB/Midlands": 1.3, "GB/Northern England": 0.8,
                 "GB/Scotland": 0.4, "GB/Northern Ireland": 0.6, "ZA": 1.8, "AU": 1.6, "NZ": 1.6, "NG": 1.5, "JM": 1.5,
                 "IN": 1.5, "US": 0.6, "CA": 0.6}),
        Outcome("short", 0.75, "short a in words like “ask” and “last”",
                {"US": 1.5, "CA": 1.5, "GB/Northern England": 1.5, "GB/Midlands": 1.3, "GB/Scotland": 2.0,
                 "GB/Northern Ireland": 2.0, "GB/Wales": 0.6, "GB/Southern England": 0.25}),
    )),
    Rule("goat", "en", _goat_vowel, 6, (
        Outcome("pure", 0.4, "says “home” and “go” with one steady vowel (“hohm”)",
                {"GB/Scotland": 5.0, "GB/Wales": 1.5, "IE": 1.3, "GB/Northern England": 0.8, "GB/Southern England": 0.3,
                 "US": 0.5, "CA": 0.5}),
    )),
    Rule("r", "en", _r_quality, 6, (
        Outcome("uvular", 0.4, "r made at the back of the mouth", {"FR": 2.5, "DE": 2.0, "BE": 1.8, "DK": 1.8}),
        Outcome("trill", 0.5, "tapped or rolled r",
                {"IT": 1.8, "ES": 1.8, "PL": 1.8, "RO": 1.8, "HR": 1.8, "FI": 1.8, "HU": 1.8, "IN": 1.6,
                 "GB/Scotland": 1.5}),
    )),
    Rule("r", "sv", _sv_r, 6, (
        Outcome("uvular", 0.6, "r made at the back of the mouth (skorrande r)", {"SE/Skåne and the south": 5}),
        Outcome("front", 0.85, "r made with the tip of the tongue", {"SE/Skåne and the south": 0.3}),
    )),
    Rule("theta", "es", _es_theta, 6, (
        Outcome("theta", 0.6, "distinguishes z/c from s (“gracias” with θ)", {"ES/Northern and central Spain": 8, "ES/Southern Spain and the Canaries": 3}),
        Outcome("s", 0.85, "says z and soft c as s (seseo)", {"ES/Northern and central Spain": 0.2, "ES/Southern Spain and the Canaries": 0.8}),
    )),
    Rule("ll", "es", _es_ll, 5, (
        Outcome("sh", 0.6, "says ll and y as “sh” (“yo” → “sho”)", {"AR": 6, "UY": 6}),
    )),
    Rule("ti", "pt", _pt_ti, 6, (
        Outcome("affricate", 0.5, "says ti/di as “tchi/dji”", {"BR": 5, "PT": 0.3}),
        Outcome("stop", 0.85, "keeps a plain t/d before i", {"PT": 1.8}),
    )),
    Rule("ig", "de", _de_ig, 5, (
        Outcome("ik", 0.7, "says final -ig as “-ik”", {"AT": 1.8, "CH": 1.8, "DE/Bavaria": 1.8, "DE/Baden-Württemberg": 1.8}),
    )),
)  # fmt: skip


class PronunciationAnalyzer:
    """Accumulates counts over a session. Stores tallies, never audio or words."""

    def __init__(self) -> None:
        self.counts: dict[tuple[str, str], Counter[str]] = {}

    def update(self, words: list[Word], phones: list[Phone], language: str) -> None:
        rules = [r for r in RULES if r.language == language]
        if not rules:
            return
        clean = [re.sub(r"[^\w']", "", w.text.lower()) for w in words]
        for index, word in enumerate(words):
            inside = [p.symbol for p in phones if word.start - EDGE <= p.time < word.end + EDGE]
            following = clean[index + 1] if index + 1 < len(clean) else ""
            for rule in rules:
                variant = rule.classify(clean[index], inside, following)
                if variant:
                    self.counts.setdefault((language, rule.name), Counter())[variant] += 1

    def observations(self) -> list[Observation]:
        found = []
        for rule in RULES:
            counts = self.counts.get((rule.language, rule.name))
            total = sum(counts.values()) if counts else 0
            if not counts or total < rule.minimum:
                continue
            for outcome in rule.outcomes:
                seen = counts[outcome.variant]
                if seen / total >= outcome.share:
                    found.append(
                        Observation(
                            f"{rule.language}:{rule.name}:{outcome.variant}",
                            "pronunciation",
                            f"{outcome.text} – {seen} of {total} words",
                            tuple(outcome.places.items()),
                        )
                    )
                    break
        return found
