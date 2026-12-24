"""Which part of Britain or Ireland an accent sounds like.

A small linear classifier on top of the GenAID network, which has already processed the audio, so
this adds next to no computing time. It was trained for this project with scripts/train_british.py
on three open corpora of volunteers who state where they are from: the crowdsourced UK and Ireland
dialect corpus (OpenSLR 83, CC BY-SA 4.0), VCTK (CC BY 4.0) and Common Voice (CC0). Only the
resulting weights are shipped, in data/british_regions.npz; no recordings.

It knows Southern England, Northern England, Wales, Scotland and Ireland. It cannot recognise the
Midlands, or tell Northern Ireland from the Republic; places.json shares those out.
"""

from __future__ import annotations

from importlib.resources import as_file, files

import numpy as np


class BritishRegions:
    def __init__(self) -> None:
        with as_file(files("voice_origin.analysis").joinpath("data", "british_regions.npz")) as path:
            with np.load(path, allow_pickle=False) as saved:
                self.labels: list[str] = saved["labels"].tolist()
                self.layers: tuple[int, ...] = tuple(saved["layers"].tolist())  # of GenAID's encoder
                self._weight = saved["weight"].astype(np.float32)  # (regions, features)
                self._bias = saved["bias"].astype(np.float32)

    def score(self, features: np.ndarray) -> dict[str, float]:
        """`features`: those hidden layers averaged over time, joined. Returns a logit per region."""
        return dict(zip(self.labels, (self._weight @ features + self._bias).tolist(), strict=True))
