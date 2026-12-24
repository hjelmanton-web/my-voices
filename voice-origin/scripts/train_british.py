"""Train and test the classifier for regions of Britain and Ireland (analysis/british.py).

    pip install -e ".[eval]"
    python scripts/train_british.py download     # streams about 60 GB, keeps about 1 GB
    python scripts/train_british.py features     # about 2 hours on 4 CPU cores, minutes on a GPU
    python scripts/train_british.py report       # accuracy on speakers left out of the training
    python scripts/train_british.py train        # writes src/voice_origin/analysis/data/british_regions.npz

Sources, all of volunteers who state where they are from:

    slr83   Crowdsourced high-quality UK and Ireland English Dialect speech data set, CC BY-SA 4.0
    vctk    CSTR VCTK corpus, CC BY 4.0
    cv      Common Voice 17, CC0. Home microphones. Most English speakers there only say "England",
            which still teaches the classifier what is *not* Scottish, Welsh or Irish.
    edacc   EdAcc, CC BY-SA. Real video calls. Used for testing only.

Everything is written to ./british-work, which you can delete afterwards.
"""

from __future__ import annotations

import argparse
import collections
import csv
import io
import json
import pickle
import random
import re
import subprocess
import tarfile
import urllib.request
from pathlib import Path

import numpy as np
import torch

from voice_origin.audio import SAMPLE_RATE, resample

WORK = Path("british-work")
OUTPUT = Path(__file__).parents[1] / "src/voice_origin/analysis/data/british_regions.npz"
HUB = "https://huggingface.co"
WINDOW = 8 * SAMPLE_RATE

REGIONS = ["Southern England", "Northern England", "Wales", "Scotland", "Ireland"]
# Known to be from England, but not from which side of the classifier's north-south divide. Also used
# for the Midlands: with only 13 speakers, a class of its own was never recognised in tests.
ENGLAND = "England"
# Northern Ireland and the Republic are one class for the same reason: they could not be told apart.
LAYERS = (16, 17, 18)  # hidden layers of GenAID's encoder; chosen, like STRENGTH, with `report`
STRENGTH = 1e-4  # weight decay

VCTK_NORTH = {"Newcastle", "NE England", "Stockton-on-tees", "Cumbria", "Cheshire", "Manchester", "York", "Yorkshire"}
VCTK_MIDLANDS = {"Birmingham", "Leicester", "Nottingham", "Staffordshire"}
SOURCES = ("slr83", "vctk", "cv")  # for training; edacc is only for testing


# --- Which region does a speaker's own description mean? -----------------------------------------


def slr83_region(config: str) -> str:
    return {
        "southern": "Southern England", "midlands": ENGLAND, "northern": "Northern England",
        "welsh": "Wales", "scottish": "Scotland", "irish": "Ireland",
    }[config.split("_")[0]]  # fmt: skip


def vctk_region(accent: str, region: str) -> str | None:
    if accent == "English":
        return (
            "Northern England" if region in VCTK_NORTH
            else ENGLAND if region in VCTK_MIDLANDS
            else "Southern England"
        )  # fmt: skip
    return {"Scottish": "Scotland", "Irish": "Ireland", "NorthernIrish": "Ireland", "Welsh": "Wales"}.get(accent)


_CV_OTHER = re.compile(
    r"india|united states|canad|austral|afric|zealand|filip|singap|malay|hong|americ|usa|germ|spanis|russia|dutch|"
    r"french|carib|west indies|niger|kenya|polish|polan|ital|swed|norw|finn|danish|slav|europ|bangla|pakis|chin|"
    r"israel|greek|swiss|romani|bulga|hungar|argent|thai|non-native|second language|catal|porto|nyc|states|u\.s|"
    r"falkland|transat|midatl|mix|years in",
    re.IGNORECASE,
)
_CV_PATTERNS = {
    "Scotland": r"scot|glasg|edinb|highland|aberdeen",
    "Wales": r"wales|welsh",
    "Ireland": r"irish|ireland|dublin|belfast|ulster",
    ENGLAND: r"midland|birming|brum|nottingh|derby|leicest|shropsh|stoke|staffs|black country|coventry|lincoln",
    "Northern England": r"yorks|lancas|lancs|liverp|scous|geord|newcas|sunder|manch|durham|northumb|cumbr|northern engl|"
    r"north of engl|north west|north east|england english,northern|cheshire",
    "Southern England": r"london|essex|kent|sussex|west country|cornw|devon|southern|south |south-|home count|cockney|"
    r"estuary|luton|bedford|surrey|hampsh|oxford|cambridge|anglia|west county|bristol|somerset",
}


def cv_region(accent: str) -> str | None:
    """Common Voice accents are free text such as 'England English,yorkshire'."""
    if not accent or _CV_OTHER.search(accent):
        return None
    if accent == "England English":
        return ENGLAND
    text = accent.lower()
    if not re.search(r"engl|brit|uk|scot|wales|welsh|ireland|irish", text):
        return None
    hits = [region for region, pattern in _CV_PATTERNS.items() if re.search(pattern, text)]
    return hits[0] if len(hits) == 1 else None


# --- Download: 5 windows of 8 s per speaker (1-2 for Common Voice) --------------------------------


def hub_files(dataset: str) -> list[str]:
    with urllib.request.urlopen(f"{HUB}/api/datasets/{dataset}") as reply:
        return [f["rfilename"] for f in json.load(reply)["siblings"]]


def decode(data: bytes) -> np.ndarray:
    """16 kHz mono with the silence at both ends removed."""
    import soundfile

    samples, rate = soundfile.read(io.BytesIO(data), dtype="float32", always_2d=True)
    x = resample(samples.mean(1), rate)
    loudness = np.sqrt(np.convolve(x**2, np.ones(400) / 400, "same"))
    loud = np.where(loudness > 0.05 * loudness.max())[0]
    return x[max(0, loud[0] - 800) : loud[-1] + 800] if loudness.max() > 0.005 else x[:0]


def windows(clips: list[np.ndarray], most: int) -> list[np.ndarray]:
    x = np.concatenate(clips)
    return [x[i * WINDOW : (i + 1) * WINDOW] for i in range(min(most, len(x) // WINDOW))]


def parquet_source(source: str, dataset: str) -> list[dict]:
    import pyarrow.parquet as pq
    from huggingface_hub import hf_hub_download

    speakers: dict[tuple, list] = collections.defaultdict(list)
    for name in (f for f in hub_files(dataset) if f.endswith(".parquet")):
        path = Path(hf_hub_download(dataset, name, repo_type="dataset", local_dir=WORK / "tmp"))
        parquet = pq.ParquetFile(path)
        columns = [c for c in parquet.schema_arrow.names if c != "audio"]
        seen: collections.Counter = collections.Counter()
        for batch in parquet.iter_batches(batch_size=64, columns=[*columns, "audio"]):
            for row in batch.to_pylist():
                if source == "vctk":
                    region, speaker = vctk_region(row["accent"], row["region"]), row["speaker_id"]
                    if row["file"].endswith("mic2.flac"):
                        continue
                else:
                    config = name.split("/")[0]
                    region, speaker = slr83_region(config), f"{config}/{row['speaker_id']}"
                seen[speaker] += 1
                if region and seen[speaker] % 7 == 1 and len(speakers[speaker, region]) < 24:
                    speakers[speaker, region].append(decode(row["audio"]["bytes"]))
        path.unlink()
        print(name, flush=True)
    return [
        {"source": source, "speaker": speaker, "region": region, "audio": x}
        for (speaker, region), clips in sorted(speakers.items())
        for x in windows(clips, 5)
    ]


def common_voice() -> list[dict]:
    """Streams the archives and keeps five clips of each speaker with a usable accent description."""
    dataset = "fsicoli/common_voice_17_0"
    regions: dict[str, set] = collections.defaultdict(set)
    clips: dict[str, list] = collections.defaultdict(list)
    csv.field_size_limit(10**9)
    for split in ("train", "dev", "test", "other"):
        url = f"{HUB}/datasets/{dataset}/resolve/main/transcript/en/{split}.tsv"
        with urllib.request.urlopen(url) as reply:
            lines = io.TextIOWrapper(reply, encoding="utf-8")
            for number, row in enumerate(csv.DictReader(lines, delimiter="\t", quoting=csv.QUOTE_NONE)):
                region = cv_region(row["accents"])
                if region:
                    regions[row["client_id"]].add(region)
                    clips[row["client_id"]].append((len(row["sentence"]), split, number // 40_000, row["path"]))
    rng = random.Random(0)
    limit = {ENGLAND: 150, "Scotland": 110, "Ireland": 80}  # there are plenty of these
    used: collections.Counter = collections.Counter()
    wanted: dict[tuple, dict] = collections.defaultdict(dict)
    for speaker in rng.sample(sorted(regions), len(regions)):
        if len(regions[speaker]) != 1:
            continue
        region = next(iter(regions[speaker]))
        used[region] += 1
        if used[region] <= limit.get(region, 999):
            longest = sorted(clips[speaker], reverse=True)[:12]
            for _, split, part, path in rng.sample(longest, min(5, len(longest))):
                wanted[split, part][path] = (speaker[:24], region)
    speakers: dict[tuple, list] = collections.defaultdict(list)
    for (split, part), names in wanted.items():
        url = f"{HUB}/datasets/{dataset}/resolve/main/audio/en/{split}/en_{split}_{part}.tar"
        stream = subprocess.Popen(["curl", "-sfL", "--retry", "3", url], stdout=subprocess.PIPE)
        with tarfile.open(fileobj=stream.stdout, mode="r|") as archive:
            for member in archive:
                key = names.pop(member.name.split("/")[-1], None)
                if key:
                    x = decode(archive.extractfile(member).read())
                    if len(x):
                        speakers[key].append(x / np.abs(x).max() * 0.4)
                if not names:
                    break
        stream.kill()
        print(split, part, flush=True)
    return [
        {"source": "cv", "speaker": speaker, "region": region, "audio": x}
        for (speaker, region), parts in sorted(speakers.items())
        for x in windows(parts, 1 if region in limit else 2)
    ]


def edacc() -> list[dict]:
    from evaluate_edacc import clips

    names = {"Southern British English": "Southern England", "Scottish English": "Scotland", "Irish English": "Ireland"}
    speakers: dict[tuple, list] = collections.defaultdict(list)
    for clip in clips():
        if clip["l1"] in names:
            speakers[clip["speaker"], names[clip["l1"]]].append(clip["audio"])
    return [
        {"source": "edacc", "speaker": speaker, "region": region, "audio": x}
        for (speaker, region), parts in sorted(speakers.items())
        for x in windows(parts, 5)
    ]


def download() -> None:
    """EdAcc is read from ./edacc-work: run `evaluate_edacc.py download` first."""
    WORK.mkdir(exist_ok=True)
    for name, collect in (
        ("slr83", lambda: parquet_source("slr83", "ylacombe/english_dialects")),
        ("vctk", lambda: parquet_source("vctk", "sanchit-gandhi/vctk")),
        ("cv", common_voice),
        ("edacc", edacc),
    ):
        path = WORK / f"{name}.windows.pkl"
        if not path.exists():
            path.write_bytes(pickle.dumps(collect()))


# --- Features: GenAID's hidden layers, averaged over each window -----------------------------------


def features() -> None:
    from voice_origin.analysis.acoustic import MODELS, VarietyClassifier, pick_device

    model = VarietyClassifier(next(m for m in MODELS if m.key == "genaid-en"), pick_device("auto"))
    result = []
    for path in sorted(WORK.glob("*.windows.pkl")):
        items = pickle.loads(path.read_bytes())
        for number, item in enumerate(items, 1):
            logits, item["features"] = model.score(item.pop("audio"), LAYERS)
            item["native"] = dict(zip(model.labels, logits.tolist(), strict=True))
            result.append(item)
            if number % 50 == 0:
                print(f"{path.stem} {number}/{len(items)}", flush=True)
    (WORK / "features.pkl").write_bytes(pickle.dumps(result))


# --- Training -------------------------------------------------------------------------------------


def speakers() -> list[dict]:
    """One averaged entry per speaker."""
    groups = collections.defaultdict(list)
    for item in pickle.loads((WORK / "features.pkl").read_bytes()):
        groups[item["source"], item["speaker"]].append(item)
    return [
        {
            "source": source,
            "speaker": speaker,
            "region": items[0]["region"],
            "features": np.mean([i["features"] for i in items], axis=0, dtype=np.float64),
            "native": {k: float(np.mean([i["native"][k] for i in items])) for k in items[0]["native"]},
        }
        for (source, speaker), items in sorted(groups.items())
    ]


def fit(people: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Logistic regression. Returns the weight (regions, features) and bias, for unscaled features."""
    raw = np.stack([p["features"] for p in people])
    mean, scale = raw.mean(0), (raw.std(0) + 1e-6) * np.sqrt(raw.shape[1])
    x = torch.tensor((raw - mean) / scale, dtype=torch.float32)
    # A speaker labelled ENGLAND counts as right for either English region.
    possible = torch.tensor(
        [[p["region"] == r or (p["region"] == ENGLAND and "England" in r) for r in REGIONS] for p in people]
    ).float()
    source = torch.tensor([SOURCES.index(p["source"]) for p in people])
    # Rare groups weigh more, but not so much that a handful of speakers dominates.
    sizes = collections.Counter((p["source"], p["region"]) for p in people)
    importance = torch.tensor(
        [sizes[p["source"], p["region"]] ** -0.5 * (0.5 if p["region"] == ENGLAND else 1) for p in people]
    ).float()
    importance /= importance.sum()

    weight = torch.zeros(x.shape[1], len(REGIONS), requires_grad=True)
    bias = torch.zeros(len(REGIONS), requires_grad=True)
    # Each source has its own mix of regions. These offsets absorb that and are then thrown away.
    offsets = torch.zeros(len(SOURCES), len(REGIONS), requires_grad=True)
    optimizer = torch.optim.LBFGS([weight, bias, offsets], max_iter=150, line_search_fn="strong_wolfe")

    def loss():
        optimizer.zero_grad()
        log_p = torch.log_softmax(x @ weight + bias + offsets[source], 1)
        value = -(importance * torch.logsumexp(log_p + torch.log(possible + 1e-9), 1)).sum()
        value = value + STRENGTH * (weight**2).sum() + 1e-2 * (offsets**2).sum()
        value.backward()
        return value

    optimizer.step(loss)
    w = weight.detach().numpy().T / scale
    return w, bias.detach().numpy() - w @ mean


def train() -> None:
    weight, bias = fit([p for p in speakers() if p["source"] in SOURCES])
    np.savez_compressed(
        OUTPUT, labels=np.array(REGIONS), layers=np.array(LAYERS), weight=weight.astype(np.float32), bias=bias.astype(np.float32)
    )
    print(f"Wrote {OUTPUT} ({OUTPUT.stat().st_size / 1000:.0f} kB)")


def report() -> None:
    """Leave out one source at a time, so that the classifier cannot profit from recognising a studio."""
    from voice_origin.analysis.calibration import british_probabilities

    people = speakers()
    rows = []
    for tested in (*SOURCES, "edacc"):
        weight, bias = fit([p for p in people if p["source"] in SOURCES and p["source"] != tested])
        group = [p for p in people if p["source"] == tested]
        for p in group:
            logits = dict(zip(REGIONS, (weight @ p["features"] + bias).tolist(), strict=True))
            probabilities = british_probabilities(logits, p["native"])
            best = max(probabilities, key=probabilities.get)
            rows.append((tested, p["region"], best, probabilities[best]))
        part = [r for r in rows if r[0] == tested and r[1] != ENGLAND]
        print(f"{tested:6} left out: {np.mean([r[1] == r[2] for r in part]):.0%} of {len(part)} speakers right")
        for region in REGIONS:
            guesses = collections.Counter(r[2] for r in part if r[1] == region)
            if guesses:
                print(f"    {region:17} {guesses[region]:3} of {guesses.total():3}   {dict(guesses.most_common())}")
    known = [r for r in rows if r[1] != ENGLAND]
    print("Is the confidence honest?")
    for low, high in ((0, 0.5), (0.5, 0.7), (0.7, 0.85), (0.85, 1.01)):
        group = [r for r in known if low <= r[3] < high]
        print(
            f"    shown {low:.0%}-{min(high, 1):.0%}: mean {np.mean([r[3] for r in group]):.0%}, "
            f"right {np.mean([r[1] == r[2] for r in group]):.0%} of {len(group)}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["download", "features", "report", "train"])
    {"download": download, "features": features, "report": report, "train": train}[parser.parse_args().step]()
