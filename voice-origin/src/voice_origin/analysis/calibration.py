"""Turn raw classifier scores into honest probabilities over places.

Raw scores cannot be used as confidence: a classifier that only knows 13 native varieties of
English will call a Swede "Canadian" and sound sure about it. For English, a small gate therefore
first decides which situation applies, from how strongly each classifier reacts:

    native      the speaker has one of the native varieties GenAID knows
    second      English is their second language, and the L1 classifier knows their first language
    neither     no model covers this speaker -> "Somewhere the models do not cover"

The numbers below were fitted on the validation speakers of EdAcc (real video calls) with
scripts/fit_calibration.py and checked on its test speakers, who were not used for fitting.
"""

from __future__ import annotations

import math

from .places import UNLISTED, Place, PlaceData

# Fitted: see the module docstring.
NATIVE_TEMPERATURE = 1.93
SECOND_TEMPERATURE = 2.54
# Rows: native, second, neither. Columns: constant, GenAID's top score, L1 model's top score.
GATE = ((-0.73, 0.26, -0.06), (-0.06, -0.29, 0.17), (0.79, 0.03, -0.10))

# There was no comparable test corpus for the other languages. These are the accuracies their
# authors report on Common Voice (none is given for Italian, so a cautious guess), lowered
# because calls are harder than read sentences. The rest is spread by the language prior.
RELIABILITY = {"commonaccent-es": 0.55, "commonaccent-de": 0.6, "commonaccent-it": 0.45}


def softmax(scores: list[float], temperature: float = 1.0) -> list[float]:
    top = max(scores)
    weights = [math.exp((s - top) / temperature) for s in scores]
    total = sum(weights)
    return [w / total for w in weights]


def acoustic_distribution(
    scores: dict[str, dict[str, float]], data: PlaceData
) -> dict[str, dict[Place, float]]:
    """{model: {label: mean logit}} -> {language: {place: probability}}"""
    result = {}
    english = _english(scores.get("genaid-en"), scores.get("l1-en"), data)
    if english:
        result["en"] = english
    for model, reliability in RELIABILITY.items():
        if model in scores:
            language = model.rpartition("-")[2]
            heard = _places(model, scores[model], 1.0, data)
            result[language] = _mix([(reliability, heard), (1 - reliability, _prior(language, data))])
    return result


def _english(
    native: dict[str, float] | None, second: dict[str, float] | None, data: PlaceData
) -> dict[Place, float] | None:
    unlisted = {Place(UNLISTED): 1.0}
    if native and second:
        features = (1.0, max(native.values()), max(second.values()))
        gate = softmax([sum(w * f for w, f in zip(row, features, strict=True)) for row in GATE])
        return _mix(
            [
                (gate[0], _places("genaid-en", native, NATIVE_TEMPERATURE, data)),
                (gate[1], _places("l1-en", second, SECOND_TEMPERATURE, data)),
                (gate[2], unlisted),
            ]
        )
    # Only one model could be loaded: it cannot tell when it is out of its depth, so hedge.
    if native:
        return _mix([(0.4, _places("genaid-en", native, NATIVE_TEMPERATURE, data)), (0.6, unlisted)])
    if second:
        return _mix([(0.4, _places("l1-en", second, SECOND_TEMPERATURE, data)), (0.6, unlisted)])
    return None


def _places(model: str, scores: dict[str, float], temperature: float, data: PlaceData) -> dict[Place, float]:
    table = data.acoustic_labels[model]
    probabilities = softmax(list(scores.values()), temperature)
    return _mix([(p, data.spread(table[label])) for label, p in zip(scores, probabilities, strict=True)])


def _prior(language: str, data: PlaceData) -> dict[Place, float]:
    weights = data.languages[language]["countries"]
    total = sum(weights.values())
    return data.spread({code: w / total for code, w in weights.items()})


def _mix(parts: list[tuple[float, dict[Place, float]]]) -> dict[Place, float]:
    mixed: dict[Place, float] = {}
    for weight, distribution in parts:
        for place, p in distribution.items():
            mixed[place] = mixed.get(place, 0.0) + weight * p
    return mixed
