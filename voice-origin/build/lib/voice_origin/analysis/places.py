"""The set of answers the system can give, and the linguistic data tables."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cached_property
from importlib.resources import files

UNLISTED = "ZZ"


@dataclass(frozen=True)
class Place:
    """A country, or one region of it. `region` is "" for countries not split further."""

    country: str
    region: str = ""


class PlaceData:
    def __init__(self) -> None:
        raw = _read("places.json")
        self.countries: dict[str, dict] = raw["countries"]
        self.languages: dict[str, dict] = raw["languages"]
        self.acoustic_labels: dict[str, dict[str, dict[str, float]]] = raw["acoustic_labels"]

    @cached_property
    def shares(self) -> dict[Place, float]:
        """Every place, with its share of its own country's probability."""
        shares = {}
        for code, info in self.countries.items():
            regions = info.get("regions") or {"": 1}
            total = sum(regions.values())
            for region, weight in regions.items():
                shares[Place(code, region)] = weight / total
        return shares

    def match(self, key: str) -> list[Place]:
        """'GB' -> all its regions; 'GB/Scotland' -> that region only."""
        code, _, region = key.partition("/")
        found = [p for p in self.shares if p.country == code and (not region or p.region == region)]
        if not found:
            raise KeyError(f"unknown place {key!r} in the data files")
        return found

    def spread(self, weights: dict[str, float]) -> dict[Place, float]:
        """Turn {"IN": 0.7, "GB/Wales": 0.3} into a distribution over places."""
        result: dict[Place, float] = {}
        for key, weight in weights.items():
            places = self.match(key)
            total = sum(self.shares[p] for p in places)
            for place in places:
                result[place] = result.get(place, 0.0) + weight * self.shares[place] / total
        return result

    def country_name(self, code: str) -> str:
        return self.countries[code]["name"]

    def language_name(self, code: str) -> str:
        return self.languages.get(code, {}).get("name", code)

    def describe(self, key: str) -> str:
        code, _, region = key.partition("/")
        return f"{region} ({self.country_name(code)})" if region else self.country_name(code)


def load_markers() -> dict[str, list[dict]]:
    return {k: v for k, v in _read("markers.json").items() if not k.startswith("_")}


def _read(name: str) -> dict:
    return json.loads(files("voice_origin.analysis").joinpath("data", name).read_text(encoding="utf-8"))
