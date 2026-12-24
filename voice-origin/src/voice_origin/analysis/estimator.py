"""Combine all evidence of a session into country and region probabilities.

This is a small, readable Bayesian model:

    P(place | speech)  ∝  P(place | language spoken)      prior, from places.json
                        × acoustic classifier evidence    calibrated in calibration.py
                        × regional words, grammar         likelihood ratios, markers.json
                        × pronunciation tallies           likelihood ratios, pronunciation.py

Two safeguards against false certainty:

* All windows come from the same voice, so they are not independent. Classifier scores are
  averaged over windows, not multiplied: talking longer makes the estimate steadier, but
  does not by itself push the confidence towards 100 %.
* "Somewhere the models do not cover" is always one of the hypotheses.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from .calibration import BRITISH, acoustic_distribution, british_probabilities
from .evidence import Observation
from .places import UNLISTED, Place, PlaceData

MIN_SECONDS = 20.0
MIN_WINDOWS = 3
MAX_CONFIDENCE = 0.90  # nothing here justifies more than this
MAX_WORDS_EVIDENCE = math.log(40)  # cap on what vocabulary and grammar can contribute together
MAX_SOUND_EVIDENCE = math.log(8)  # lower: the acoustic classifiers hear the same sounds

UNLISTED_MAJORITY = 0.5
# How much likelier the focus country is than the accent models alone would say. Deliberately mild: at 10,
# most foreign speakers in EdAcc were called British. The region is answered separately, see _region.
FOCUS_ODDS = 3.0
FOCUS_COUNTRIES = ("GB", "IE")  # Ireland too, or Irish speakers would be pushed over to the UK

REGION_MIN_SHARE = 0.5  # the region must be more likely than all others in the country together
REGION_MIN_GAIN = 1.3  # ... and the speech, not just population size, must point to it


@dataclass
class Guess:
    name: str
    confidence: float
    level: str  # "very low", "low", "medium" or "high"


@dataclass
class Evidence:
    kind: str
    text: str
    points_to: str
    supports_estimate: bool


@dataclass
class Estimate:
    ready: bool
    seconds: float
    windows: int
    languages: list[str] = field(default_factory=list)
    country: Guess | None = None
    region: Guess | None = None
    region_note: str = ""
    evidence: list[Evidence] = field(default_factory=list)
    alternatives: list[Guess] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_text(self) -> str:
        if not self.ready or not self.country:
            return f"Still collecting speech: {self.seconds:.0f} of about {MIN_SECONDS:.0f} seconds so far."
        lines = [f"Country: {self.country.name} ({self.country.confidence:.0%}, {self.country.level} confidence)"]
        if self.region:
            basis = f", {self.region_note}" if self.region_note else ""
            level = f"{self.region.level} confidence{basis}"
            lines.append(f"Region: {self.region.name} ({self.region.confidence:.0%}, {level})")
        else:
            lines.append(f"Region: {self.region_note}")
        lines += ["", "Evidence:"]
        lines += [
            f"- [{e.kind}] {e.text} → {e.points_to}" + ("" if e.supports_estimate else " (points elsewhere)")
            for e in self.evidence
        ] or ["- none yet"]
        if self.alternatives:
            lines += ["", "Alternative possibilities:"]
            lines += [f"- {a.name} ({a.confidence:.0%})" for a in self.alternatives]
        lines += [""] + self.notes
        return "\n".join(lines).strip()


class Estimator:
    def __init__(self, data: PlaceData | None = None, focus: str | None = None) -> None:
        """`focus="GB"`: the participant is probably British, and the question is from which part."""
        self.data = data or PlaceData()
        self.focus = focus
        self._seconds = 0.0
        self._windows = 0
        self._language_seconds: dict[str, float] = defaultdict(float)
        # model key -> label -> logit summed over windows, weighted by their length
        self._logits: dict[str, dict[str, float]] = {}
        self._logit_seconds: dict[str, float] = defaultdict(float)
        self._lexical: dict[str, Observation] = {}
        self._lexical_counts: dict[str, int] = defaultdict(int)
        self._pronunciation: list[Observation] = []

    def add_window(
        self,
        *,
        seconds: float,
        language: str,
        acoustic: dict[str, dict[str, float]],
        lexical: list[Observation],
        pronunciation: list[Observation],
    ) -> None:
        self._seconds += seconds
        self._windows += 1
        self._language_seconds[language] += seconds
        for model, scores in acoustic.items():
            totals = self._logits.setdefault(model, dict.fromkeys(scores, 0.0))
            for label, logit in scores.items():
                totals[label] += logit * seconds
            self._logit_seconds[model] += seconds
        for item in lexical:
            self._lexical[item.key] = item
            self._lexical_counts[item.key] += 1
        self._pronunciation = pronunciation

    def estimate(self) -> Estimate:
        result = Estimate(
            ready=self._seconds >= MIN_SECONDS and self._windows >= MIN_WINDOWS,
            seconds=round(self._seconds, 1),
            windows=self._windows,
            languages=[self.data.language_name(code) for code in self._main_languages()],
        )
        if not result.ready:
            return result

        acoustic = self._acoustic_by_language()
        posterior = self._posterior(acoustic)
        countries: dict[str, float] = defaultdict(float)
        for place, p in posterior.items():
            countries[place.country] += p
        ranked = sorted(countries, key=countries.__getitem__, reverse=True)
        best = ranked[0]
        # "Not covered" stands for some 150 countries at once, so it often leads a close field.
        # Name the best single country - with its low percentage - unless the odds are against
        # every country we could name.
        if best == UNLISTED and countries[best] < UNLISTED_MAJORITY:
            best = ranked[1]
        ranked.remove(best)

        result.country = _guess(self.data.country_name(best), countries[best])
        # With a focus on Britain, "which part of Britain?" is answered whatever the country guess is.
        focused = self.focus is not None and self._main_languages()[0] == "en"
        about = self.focus if focused else best
        assumed = "if they are British" if focused else ""
        result.region, result.region_note, region_place = self._region(about, countries[about], posterior, assumed)
        result.evidence = self._evidence(best, region_place, acoustic)
        result.alternatives = self._alternatives(ranked, countries, posterior, region_place, assumed)
        result.notes = self._notes(best, countries[best], acoustic)
        if BRITISH in self._logits and region_place and region_place.region in ("Southern England", "Northern England"):
            result.notes.insert(0, "Midlands and Welsh accents are often mistaken for southern or northern English ones.")
        return result

    # --- Probability ----------------------------------------------------------------------

    def _main_languages(self) -> list[str]:
        return sorted(self._language_seconds, key=self._language_seconds.__getitem__, reverse=True)

    def _averaged_logits(self) -> dict[str, dict[str, float]]:
        return {
            model: {label: total / self._logit_seconds[model] for label, total in totals.items()}
            for model, totals in self._logits.items()
        }

    def _acoustic_by_language(self) -> dict[str, dict[Place, float]]:
        return acoustic_distribution(self._averaged_logits(), self.data)

    def _posterior(self, acoustic: dict[str, dict[Place, float]]) -> dict[Place, float]:
        shares = self.data.shares
        log_p = dict.fromkeys(shares, 0.0)
        flat = 1.0 / len(self.data.countries)
        for language, seconds in self._language_seconds.items():
            weight = seconds / self._seconds
            info = self.data.languages.get(language, {"countries": {"ZZ": 80}})
            floor = info["countries"].get("*", 0.05)
            sounds = acoustic.get(language)
            for place, share in shares.items():
                value = info["countries"].get(place.country, floor) * share
                if sounds is not None:
                    value *= sounds.get(place, 0.0) / (flat * share)
                log_p[place] += weight * math.log(value + 1e-9)

        # Repeating a favourite word adds little; a second, different word counts in full.
        words = self._log_ratios(
            [(o, 1 + 0.15 * min(self._lexical_counts[k] - 1, 3)) for k, o in self._lexical.items()],
            MAX_WORDS_EVIDENCE,
        )
        sounds_heard = self._log_ratios([(o, 1.0) for o in self._pronunciation], MAX_SOUND_EVIDENCE)
        for place in shares:
            log_p[place] += words[place] + sounds_heard[place]

            if self.focus and place.country in FOCUS_COUNTRIES and "en" in self._language_seconds:
                log_p[place] += math.log(FOCUS_ODDS)

        top = max(log_p.values())
        weights = {place: math.exp(value - top) for place, value in log_p.items()}
        total = sum(weights.values())
        return {place: w / total for place, w in weights.items()}

    def _log_ratios(self, items: list[tuple[Observation, float]], cap: float) -> dict[Place, float]:
        total = dict.fromkeys(self.data.shares, 0.0)
        for observation, weight in items:
            for place, ratio in self._ratio_per_place(observation).items():
                total[place] += weight * math.log(ratio)
        return {place: max(-cap, min(cap, value)) for place, value in total.items()}

    def _ratio_per_place(self, observation: Observation) -> dict[Place, float]:
        """An entry for a region overrides the entry for its whole country."""
        ratios: dict[Place, float] = {}
        for key, ratio in sorted(observation.places, key=lambda item: "/" in item[0]):
            for place in self.data.match(key):
                ratios[place] = ratio
        return ratios

    # --- Presentation ---------------------------------------------------------------------

    def _region(
        self, country: str, country_p: float, posterior: dict[Place, float], assumed: str
    ) -> tuple[Guess | None, str, Place | None]:
        """With a focus country, the confidence is for "which part, if they are from there"."""
        within = {p: v / country_p for p, v in posterior.items() if p.country == country}
        if country == UNLISTED:
            return None, "Not available", None
        if len(within) < 2:
            return None, "This version does not divide this country into regions", None
        best = max(within, key=within.__getitem__)
        # The model for British regions is calibrated, so its best guess can be shown as it is.
        measured = country == "GB" and BRITISH in self._logits
        if not measured and (
            within[best] < REGION_MIN_SHARE or within[best] < REGION_MIN_GAIN * self.data.shares[best]
        ):
            return None, "Not enough regional evidence yet", None
        return _guess(best.region, within[best] * (1 if assumed else country_p)), assumed, best

    def _evidence(
        self, country: str, region: Place | None, acoustic: dict[str, dict[Place, float]]
    ) -> list[Evidence]:
        items = []
        for language in self._main_languages()[:2]:
            info = self.data.languages.get(language)
            if info and info["strength"] != "weak":
                likely = [c for c in sorted(info["countries"], key=info["countries"].get, reverse=True) if c not in ("*", UNLISTED)]
                items.append(
                    Evidence(
                        "language",
                        f"Speaks {info['name']}. This says where the language is common, not where someone is from",
                        ", ".join(map(self.data.country_name, likely[:3])),
                        country in info["countries"],
                    )
                )
        for language, distribution in acoustic.items():
            per_country: dict[str, float] = defaultdict(float)
            for place, p in distribution.items():
                per_country[place.country] += p
            top = sorted((c for c in per_country if c != UNLISTED), key=per_country.__getitem__, reverse=True)[:3]
            top = [c for c in top if per_country[c] >= 0.03] or top[:1]
            items.append(
                Evidence(
                    "overall sound",
                    f"Accent models compare the {self.data.language_name(language)} to: "
                    + ", ".join(f"{self.data.country_name(c)} {per_country[c]:.0%}" for c in top),
                    self.data.country_name(top[0]),
                    top[0] == country,
                )
            )
        if BRITISH in self._logits and (region.country if region else country) in ("GB", "IE"):
            averaged = self._averaged_logits()
            regions = british_probabilities(averaged[BRITISH], averaged["genaid-en"])
            top = sorted(regions, key=regions.__getitem__, reverse=True)[:3]
            here = region.region if region else self.data.country_name(country)
            items.append(
                Evidence(
                    "regional sound",
                    "Within Britain and Ireland, the accent is closest to: "
                    + ", ".join(f"{name} {regions[name]:.0%}" for name in top if regions[name] >= 0.03),
                    top[0],
                    top[0] == here,
                )
            )
        for observation in [*self._pronunciation, *self._lexical.values()]:
            items.append(self._describe(observation, country, region))
        return items

    def _describe(self, observation: Observation, country: str, region: Place | None) -> Evidence:
        favoured = [k for k, ratio in sorted(observation.places, key=lambda i: -i[1]) if ratio > 1]
        ratios = self._ratio_per_place(observation)
        if region:
            here = ratios.get(region, 1.0)
        else:
            here = max((r for p, r in ratios.items() if p.country == country), default=1.0)
        text = observation.text
        count = self._lexical_counts.get(observation.key, 0)
        if count > 1:
            text += f" (heard in {count} stretches of speech)"
        against = [k for k, ratio in observation.places if ratio < 1]
        points_to = ", ".join(map(self.data.describe, favoured[:4])) or (
            "not " + ", ".join(map(self.data.describe, against[:3]))
        )
        return Evidence(observation.kind, text, points_to, here > 1 or (not favoured and here == 1))

    def _alternatives(
        self,
        ranked: list[str],
        countries: dict[str, float],
        posterior: dict[Place, float],
        region: Place | None,
        assumed: str,
    ) -> list[Guess]:
        options: list[tuple[str, float]] = [(self.data.country_name(c), countries[c]) for c in ranked]
        if region and assumed:
            total = countries[region.country]
            others = [
                (f"{p.region}, {assumed}", v / total)
                for p, v in posterior.items()
                if p.country == region.country and p != region
            ]
            others.sort(key=lambda o: o[1], reverse=True)
            return [_guess(name, p) for name, p in others[:3] + options[:3] if p >= 0.03]
        if region:
            options += [
                (f"{p.region} ({self.data.country_name(p.country)})", v)
                for p, v in posterior.items()
                if p.country == region.country and p != region
            ]
        options.sort(key=lambda o: o[1], reverse=True)
        return [_guess(name, p) for name, p in options[:5] if p >= 0.03]

    def _notes(self, best: str, confidence: float, acoustic: dict[str, dict[Place, float]]) -> list[str]:
        notes = ["This describes how the speech sounds. It does not establish nationality, birthplace or ethnicity."]
        if not acoustic and not self._lexical and not self._pronunciation:
            notes.insert(0, "Based only on which language is spoken. No accent evidence has been found yet.")
        elif set(acoustic) - {"en"}:
            notes.append("Confidence for this language has not been checked against real recordings.")
        elif confidence < 0.25:
            # Measured with scripts/evaluate_edacc.py; see "How accurate is it?" in the README.
            notes.insert(0, "Very low confidence: in tests on real calls, country guesses like this were right about 1 time in 5.")
        if best == UNLISTED:
            notes.insert(0, "The speech does not fit any place the models know well.")
        return notes


def _guess(name: str, p: float) -> Guess:
    p = min(p, MAX_CONFIDENCE)
    level = "high" if p >= 0.7 else "medium" if p >= 0.4 else "low" if p >= 0.25 else "very low"
    return Guess(name, round(p, 3), level)
