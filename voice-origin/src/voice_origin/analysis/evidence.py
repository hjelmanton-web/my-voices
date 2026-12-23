"""The common currency of all analysers: an observation and which places it favours."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    """One thing that was noticed in one window of speech.

    `places` maps a country code or 'CODE/Region' to a likelihood ratio: how much more likely
    this is from someone from there than from someone from elsewhere. Below 1 is evidence against.
    """

    key: str  # identical keys are the same finding seen again
    kind: str  # "pronunciation", "vocabulary", "expression" or "grammar"
    text: str  # shown to the user
    places: tuple[tuple[str, float], ...]
