"""Refit the English calibration constants after changing an accent model.

Uses the scores written by `evaluate_edacc.py score`. Fits on EdAcc's validation speakers only,
so that `evaluate_edacc.py report` on the test speakers stays a fair check. Paste the printed
constants into src/voice_origin/analysis/calibration.py.
"""

from __future__ import annotations

import pickle

import torch
from evaluate_edacc import TRUTH, WORK, per_speaker

from voice_origin.analysis.places import PlaceData

NATIVE = {
    "Southern British English", "Scottish English", "Mainstream US English", "Irish English", "Indian English",
    "Hindi", "South African English", "Filipino", "Tagalog", "Urdu", "Sinhalese",
}  # fmt: skip


def label_to_country(model: str, labels: list[str], data: PlaceData, countries: list[str]) -> torch.Tensor:
    matrix = torch.zeros(len(labels), len(countries))
    for row, label in enumerate(labels):
        for place, p in data.spread(data.acoustic_labels[model][label]).items():
            matrix[row, countries.index(place.country)] += p
    return matrix


def fit(speakers: list[dict], data: PlaceData, strength: float = 0.02):
    countries = list(data.countries)
    a, b = (torch.tensor([list(s["scores"][m].values()) for s in speakers]) for m in ("genaid-en", "l1-en"))
    to_a = label_to_country("genaid-en", list(speakers[0]["scores"]["genaid-en"]), data, countries)
    to_b = label_to_country("l1-en", list(speakers[0]["scores"]["l1-en"]), data, countries)
    truth = torch.tensor([countries.index(TRUTH[s["l1"]]) for s in speakers])
    group = torch.tensor([0 if s["l1"] in NATIVE else 2 if TRUTH[s["l1"]] == "ZZ" else 1 for s in speakers])
    features = torch.stack([torch.ones(len(speakers)), a.max(1).values, b.max(1).values], 1)
    unlisted = torch.nn.functional.one_hot(torch.tensor(countries.index("ZZ")), len(countries)).float()

    gate = torch.zeros(3, 3, requires_grad=True)
    log_t = torch.zeros(2, requires_grad=True)
    optimizer = torch.optim.LBFGS([gate, log_t], max_iter=500, line_search_fn="strong_wolfe")

    def loss():
        optimizer.zero_grad()
        g = features @ gate.T
        p = g.softmax(1)
        mixed = (
            p[:, :1] * (a / log_t[0].exp()).softmax(1) @ to_a
            + p[:, 1:2] * (b / log_t[1].exp()).softmax(1) @ to_b
            + p[:, 2:] * unlisted
        )
        # A little smoothing: one confidently wrong label must not dominate the fit.
        nll = -(0.99 * mixed[range(len(truth)), truth] + 0.01 / len(countries)).log().mean()
        value = nll + torch.nn.functional.cross_entropy(g, group) + strength * (gate**2).sum() + strength * (log_t**2).sum()
        value.backward()
        return value

    optimizer.step(loss)
    return gate.detach(), log_t.detach().exp()


if __name__ == "__main__":
    everyone = per_speaker(pickle.loads((WORK / "scores.pkl").read_bytes()))
    known = [s for s in everyone if s["l1"] in TRUTH and s["split"] == "validation"]
    gate, temperatures = fit(known, PlaceData())
    print(f"NATIVE_TEMPERATURE = {temperatures[0]:.2f}\nSECOND_TEMPERATURE = {temperatures[1]:.2f}")
    print("GATE = (" + ", ".join("(" + ", ".join(f"{v:.2f}" for v in row) + ")" for row in gate.tolist()) + ")")
