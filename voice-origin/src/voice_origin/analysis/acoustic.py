"""Pretrained accent classifiers, run locally with plain torch + transformers.

Two architectures are implemented:

* `VarietyClassifier` - XLSR + mean pooling + small MLP. Used by GenAID (native varieties of
  English) and by the CommonAccent models for Spanish, German and Italian.
* `FirstLanguageClassifier` - WavLM + statistics pooling + cosine head. Recognises the first
  language behind second-language English.

Each `score()` returns the mean logit per label for one window (GenAID's hidden layer also feeds
the classifier for British regions in british.py). Turning logits into
calibrated evidence is the job of `estimator.py`.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
import transformers
from huggingface_hub import hf_hub_download
from torch import nn
from transformers import Wav2Vec2Config, Wav2Vec2Model, WavLMConfig, WavLMModel

from .british import BritishRegions
from .calibration import BRITISH

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000

# Large-model settings shared by XLSR-53 and WavLM-large.
_LARGE = dict(
    hidden_size=1024,
    num_hidden_layers=24,
    num_attention_heads=16,
    intermediate_size=4096,
    do_stable_layer_norm=True,
    feat_extract_norm="layer",
)


@dataclass(frozen=True)
class ModelSpec:
    key: str
    repo: str
    revision: str  # pinned, so a changed upstream file cannot silently change results
    languages: tuple[str, ...]
    kind: str  # "variety" or "first_language"
    label_file: str = ""


MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        "genaid-en", "jzmzhong/accent-id-genaid", "dc2f8494bd372cf340d9bb9ce5bbd7a44913095a",
        ("en",), "variety", "accent_encoder.txt",
    ),
    ModelSpec(
        "l1-en", "camillebrl/european_accent_in_english_classification", "96fffa47c2d951826a3c0f62299d6104ae5427e2",
        ("en",), "first_language",
    ),
    ModelSpec(
        "commonaccent-es", "Jzuluaga/accent-id-commonaccent_xlsr-es-spanish",
        "0eff6f06bdbbcd75cafe3260c00a93985ca36d2d", ("es",), "variety", "label_encoder.txt",
    ),
    ModelSpec(
        "commonaccent-de", "Jzuluaga/accent-id-commonaccent_xlsr-de-german",
        "0d2987c304ae5de96bdcfe83a089e0324703f953", ("de",), "variety", "label_encoder.txt",
    ),
    ModelSpec(
        "commonaccent-it", "Jzuluaga/accent-id-commonaccent_xlsr-it-italian",
        "b1ebc8ca0c183bb006c485cfa1581731d4ba03e9", ("it",), "variety", "label_encoder.txt",
    ),
)  # fmt: skip


def parse_label_file(text: str) -> list[str]:
    """SpeechBrain label files hold lines such as `'scottish' => 7`, ended by a ==== line."""
    labels: dict[int, str] = {}
    for line in text.splitlines():
        if line.startswith("="):
            break
        name, _, index = line.rpartition(" => ")
        labels[int(index)] = name.strip().strip("'")
    return [labels[i] for i in range(len(labels))]


class VarietyClassifier:
    def __init__(self, spec: ModelSpec, device: str) -> None:
        self.spec, self.device = spec, device
        self.labels = parse_label_file(Path(_fetch(spec, spec.label_file)).read_text(encoding="utf-8"))

        encoder = Wav2Vec2Model(Wav2Vec2Config(**_LARGE, conv_bias=True))
        state = torch.load(_fetch(spec, "wav2vec2.ckpt"), map_location="cpu", weights_only=True)
        _load(encoder, {k.removeprefix("model."): v for k, v in state.items()})
        self.encoder = encoder.eval().to(device)

        head = torch.load(_fetch(spec, "model.ckpt"), map_location="cpu", weights_only=True)
        width = head["0.linear.w.weight"].shape[0]
        self.head = nn.Sequential(
            nn.Linear(1024, width), nn.GELU(), nn.Linear(width, width), nn.GELU(),
            nn.Linear(width, len(self.labels), bias=False),
        )  # fmt: skip
        self.head.load_state_dict(
            {
                "0.weight": head["0.linear.w.weight"], "0.bias": head["0.linear.w.bias"],
                "2.weight": head["0.linear_0.w.weight"], "2.bias": head["0.linear_0.w.bias"],
                "4.weight": head["1.w.weight"],
            }
        )  # fmt: skip
        self.head.eval().to(device)

    @torch.inference_mode()
    def score(self, audio: np.ndarray, layers: tuple[int, ...] = ()) -> tuple[np.ndarray, np.ndarray]:
        """The logits, and the given hidden layers of the encoder averaged over time and joined."""
        x = torch.from_numpy(audio).float().to(self.device)[None]
        x = F.layer_norm(x, x.shape)
        states = self.encoder(x, output_hidden_states=True).hidden_states
        hidden = F.layer_norm(states[-1], states[-1].shape)
        logits = self.head(hidden.mean(dim=1))[0]
        features = [states[i][0].mean(dim=0).float().cpu().numpy() for i in layers]
        return logits.float().cpu().numpy(), np.concatenate(features or [np.empty(0)])


class FirstLanguageClassifier(nn.Module):
    """Re-implementation of the inference path described in the model card."""

    def __init__(self, spec: ModelSpec, device: str) -> None:
        super().__init__()
        from safetensors.torch import load_file

        # transformers 5 loads these weights without error but labels every speaker the same.
        if int(transformers.__version__.split(".")[0]) >= 5:
            raise RuntimeError("the first-language accent model needs transformers 4: pip install 'transformers<5'")

        self.spec, self.device = spec, device
        config = json.loads(Path(_fetch(spec, "config.json")).read_text(encoding="utf-8"))
        self.labels: list[str] = config["labels"]
        self.scale: float = config["scale"]
        self.chunk = int(config["chunk_seconds"] * SAMPLE_RATE)

        self.wavlm = WavLMModel(WavLMConfig(**_LARGE, num_buckets=320, max_bucket_distance=800))
        self.layer_weights = nn.Parameter(torch.zeros(25))
        self.affine1 = nn.Linear(2048, 512)
        self.norm1 = nn.BatchNorm1d(512, affine=False, eps=1e-3)
        self.affine2 = nn.Linear(512, 250)
        self.norm2 = nn.BatchNorm1d(250, affine=False, eps=1e-3)
        self.class_weight = nn.Parameter(torch.zeros(len(self.labels), 250))

        renamed = {}
        for key, value in load_file(_fetch(spec, "model.safetensors")).items():
            key = key.replace("top_layers.batchnorm", "norm").replace("top_layers.", "")
            key = "class_weight" if key == "head.weight" else key
            if key in ("affine1.weight", "affine2.weight"):
                value = value.squeeze(-1)  # 1x1 convolution stored as (out, in, 1)
            renamed[key] = value
        _load(self, renamed)
        self.eval().to(device)

    @torch.inference_mode()
    def score(self, audio: np.ndarray, layers: tuple[int, ...] = ()) -> tuple[np.ndarray, None]:
        # Trained on 4 s crops: average evenly spaced crops that cover the window about once.
        count = max(1, round(len(audio) / self.chunk))
        starts = np.linspace(0, max(0, len(audio) - self.chunk), count).astype(int)
        crops = [audio[s : s + self.chunk] for s in starts]
        crops = [np.pad(c, (0, self.chunk - len(c))) for c in crops]
        x = torch.from_numpy(np.stack(crops)).float().to(self.device)
        x = (x - x.mean(1, keepdim=True)) / (x.std(1, keepdim=True) + 1e-5)
        layers = torch.stack(self.wavlm(x, output_hidden_states=True).hidden_states)
        weights = torch.softmax(self.layer_weights, 0).view(-1, 1, 1, 1)
        features = (layers * weights).sum(0)
        stats = torch.cat([features.mean(1), features.var(1).clamp(min=1e-10).sqrt()], dim=1)
        embedding = self.norm1(F.relu(self.affine1(stats)))
        embedding = self.norm2(F.relu(self.affine2(embedding)))
        logits = self.scale * F.linear(F.normalize(embedding), F.normalize(self.class_weight))
        return logits.mean(0).float().cpu().numpy(), None


class AcousticModels:
    """Loads classifiers the first time their language is heard."""

    def __init__(self, device: str) -> None:
        self.device = device
        self._loaded: dict[str, VarietyClassifier | FirstLanguageClassifier] = {}
        self._failed: set[str] = set()
        self._british = BritishRegions()

    def score(self, audio: np.ndarray, language: str) -> dict[str, dict[str, float]]:
        """{model key: {label: logit}} for every classifier that covers `language`."""
        results = {}
        for spec in MODELS:
            if language not in spec.languages or spec.key in self._failed:
                continue
            try:
                model = self.load(spec)
            except Exception:
                # Typically: no disk space or no network on first use. Carry on with the other evidence.
                log.exception("Could not load accent model %s; continuing without it", spec.repo)
                self._failed.add(spec.key)
                continue
            logits, features = model.score(audio, self._british.layers)
            results[spec.key] = dict(zip(model.labels, logits.tolist(), strict=True))
            if spec.key == "genaid-en":
                results[BRITISH] = self._british.score(features)
        return results

    def load(self, spec: ModelSpec) -> VarietyClassifier | FirstLanguageClassifier:
        if spec.key not in self._loaded:
            log.info("Loading accent model %s (about 1.3 GB on first use)", spec.repo)
            cls = VarietyClassifier if spec.kind == "variety" else FirstLanguageClassifier
            self._loaded[spec.key] = cls(spec, self.device)
        return self._loaded[spec.key]


def pick_device(setting: str) -> str:
    if setting == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    return setting


def download(spec: ModelSpec) -> None:
    """Fetch a model's files into the Hugging Face cache without loading it into memory."""
    if spec.kind == "variety":
        filenames = [spec.label_file, "wav2vec2.ckpt", "model.ckpt"]
    else:
        filenames = ["config.json", "model.safetensors"]
    for filename in filenames:
        _fetch(spec, filename)


def _fetch(spec: ModelSpec, filename: str) -> str:
    return hf_hub_download(spec.repo, filename, revision=spec.revision)


def _load(module: nn.Module, state: dict[str, torch.Tensor]) -> None:
    """Load weights and refuse a partial load, which would give confident nonsense."""
    # Checkpoints from before torch 2.1 name the weight-normalised convolution differently.
    state = {
        k.replace("conv.weight_g", "conv.parametrizations.weight.original0").replace(
            "conv.weight_v", "conv.parametrizations.weight.original1"
        ): v
        for k, v in state.items()
    }
    missing, unexpected = module.load_state_dict(state, strict=False)
    # The mask embedding is only used in training.
    missing = [k for k in missing if not k.endswith("masked_spec_embed")]
    if missing or unexpected:
        raise RuntimeError(f"model weights do not fit: missing {missing[:3]}, unexpected {unexpected[:3]}")
