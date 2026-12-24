"""Measure the English accent models on EdAcc, a corpus of real video-call conversations.

EdAcc (Edinburgh International Accents of English Corpus, CC BY-SA) resembles Discord calls:
spontaneous speech, home microphones, compressed audio. None of the models was trained on it.

    pip install -e ".[eval]"
    python scripts/evaluate_edacc.py download            # about 7 GB
    python scripts/evaluate_edacc.py score               # hours on a laptop CPU, minutes on a GPU
    python scripts/evaluate_edacc.py report              # with the default focus on Britain
    python scripts/evaluate_edacc.py report-world        # with FOCUS_COUNTRY=none

Everything is written to ./edacc-work, which you can delete afterwards.
"""

from __future__ import annotations

import argparse
import collections
import io
import pickle
import random
import wave
from pathlib import Path

import numpy as np

from voice_origin.analysis.acoustic import MODELS, AcousticModels, pick_device
from voice_origin.analysis.estimator import MIN_SECONDS, MIN_WINDOWS, Estimator
from voice_origin.analysis.places import PlaceData
from voice_origin.audio import resample

WORK = Path("edacc-work")
CLIPS_PER_SPEAKER = 4

# EdAcc's first-language label -> the country code we hope to see. Languages whose country the
# models cannot name ("ZZ") test whether the system admits that it does not know.
TRUTH = {
    "Southern British English": "GB", "Scottish English": "GB", "Mainstream US English": "US",
    "Irish English": "IE", "Indian English": "IN", "Hindi": "IN", "South African English": "ZA",
    "Filipino": "PH", "Tagalog": "PH", "Vietnamese": "VN", "Italian": "IT", "French": "FR",
    "German": "DE", "Dutch": "NL", "Polish": "PL", "Romanian": "RO", "Lithuanian": "LT",
    "Spanish": "ES", "Spanish (Mexican)": "MX", "Catalan": "ES", "Urdu": "PK", "Sinhalese": "LK",
    "Jamaican English": "ZZ", "Nigerian English": "ZZ", "Kenyan English": "ZZ", "Ghanain English": "ZZ",
    "Mandarin": "ZZ", "Bulgarian": "ZZ", "Macedonian": "ZZ", "Hebrew": "ZZ", "Indonesian": "ZZ",
    "Bahasa": "ZZ", "Maltese": "ZZ", "Japanese": "ZZ", "Icelandic": "ZZ", "Russian": "ZZ",
    "Korean": "ZZ", "Montenegrin": "ZZ", "Arabic": "ZZ", "Portoguese": "ZZ",
}  # fmt: skip


def download() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download("edinburghcstr/edacc", repo_type="dataset", local_dir=WORK / "data", allow_patterns="data/*.parquet")


def clips() -> list[dict]:
    """A few random 5-10 s clips per speaker, taken from each speaker's 30 longest."""
    import pyarrow.parquet as pq

    speakers = collections.defaultdict(list)
    for path in sorted((WORK / "data").rglob("*.parquet")):
        parquet = pq.ParquetFile(path)
        for group in range(parquet.num_row_groups):
            for row in parquet.read_row_group(group, columns=["speaker", "l1", "audio"]).to_pylist():
                data = row["audio"]["bytes"]
                if len(data) > 200_000:
                    split = "validation" if "validation" in path.name else "test"
                    speakers[row["speaker"]].append((row["l1"], split, data))
    rng, chosen = random.Random(0), []
    for speaker, rows in sorted(speakers.items()):
        rows = sorted(rows, key=lambda r: len(r[2]), reverse=True)[:30]
        rng.shuffle(rows)
        kept = 0
        for l1, split, data in rows:
            with wave.open(io.BytesIO(data)) as f:
                rate, seconds = f.getframerate(), f.getnframes() / f.getframerate()
                samples = np.frombuffer(f.readframes(10 * rate), "<i2").reshape(-1, f.getnchannels()).mean(1) / 32768
            if 5 <= seconds <= 25 and kept < CLIPS_PER_SPEAKER:
                chosen.append(dict(speaker=speaker, l1=l1, split=split, audio=resample(samples.astype(np.float32), rate)))
                kept += 1
    return chosen


def score() -> None:
    models = AcousticModels(pick_device("auto"))
    selected = clips()
    for number, clip in enumerate(selected, 1):
        clip["scores"] = models.score(clip.pop("audio"), "en")
        if not {m.key for m in MODELS if "en" in m.languages} <= set(clip["scores"]):
            raise SystemExit("An accent model could not be loaded; see the log.")
        if number % 20 == 0:
            print(f"{number}/{len(selected)} clips", flush=True)
    (WORK / "scores.pkl").write_bytes(pickle.dumps(selected))


def per_speaker(scored: list[dict]) -> list[dict]:
    """Average each speaker's logits, as the estimator does over a session."""
    groups = collections.defaultdict(list)
    for clip in scored:
        groups[clip["speaker"]].append(clip)
    result = []
    for speaker, items in groups.items():
        scores = {
            model: {label: float(np.mean([i["scores"][model][label] for i in items])) for label in labels}
            for model, labels in items[0]["scores"].items()
        }
        result.append(dict(speaker=speaker, l1=items[0]["l1"], split=items[0]["split"], scores=scores))
    return result


def report(focus: str | None = "GB") -> None:
    """Send the scores through the real estimator, without the word and sound evidence."""
    data = PlaceData()
    codes = {info["name"]: code for code, info in data.countries.items()}
    rows = []
    for speaker in per_speaker(pickle.loads((WORK / "scores.pkl").read_bytes())):
        truth = TRUTH.get(speaker["l1"])
        if truth is None:
            continue
        estimator = Estimator(data, focus)
        for _ in range(MIN_WINDOWS):
            estimator.add_window(
                seconds=MIN_SECONDS, language="en", acoustic=speaker["scores"], lexical=[], pronunciation=[]
            )
        result = estimator.estimate()
        ranked = [codes[g.name] for g in [result.country, *result.alternatives] if g.name in codes]
        rows.append((speaker["split"], speaker["l1"], truth, ranked, result.country.confidence))

    for split in ("validation", "test"):
        part = [r for r in rows if r[0] == split]
        for name, group in (
            ("country is one the models know", [r for r in part if r[2] != "ZZ"]),
            ("country is not covered", [r for r in part if r[2] == "ZZ"]),
        ):
            if group:
                top1 = np.mean([r[3][0] == r[2] for r in group])
                top3 = np.mean([r[2] in r[3][:3] for r in group])
                print(f"{split:10} {name:32} {len(group):3} speakers  first guess {top1:.0%}  in top three {top3:.0%}")
    print("\nIs the confidence honest? (all speakers)")
    for low, high in ((0, 0.25), (0.25, 0.4), (0.4, 0.7), (0.7, 1.01)):
        group = [r for r in rows if low <= r[4] < high]
        if group:
            print(
                f"  shown {low:.0%}-{min(high, 1):.0%}: mean {np.mean([r[4] for r in group]):.0%}, "
                f"correct {np.mean([r[3][0] == r[2] for r in group]):.0%} of {len(group)} speakers"
            )
    print("\nPer accent (correct / speakers):")
    accents = collections.defaultdict(list)
    for r in rows:
        accents[(r[1], r[2])].append(r[3][0])
    for (l1, truth), guesses in sorted(accents.items(), key=lambda i: -len(i[1])):
        print(f"  {l1:26} {guesses.count(truth)}/{len(guesses)}  {dict(collections.Counter(guesses).most_common(4))}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["download", "score", "report", "report-world"])
    steps = {"download": download, "score": score, "report": report, "report-world": lambda: report(None)}
    steps[parser.parse_args().step]()
