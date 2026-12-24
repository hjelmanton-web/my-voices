"""Language-independent phoneme recognition.

Whisper writes "water" however it was said. This model writes down the sounds instead, which
is what makes statements such as "drops the r in *car*" possible.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from huggingface_hub import hf_hub_download

log = logging.getLogger(__name__)

REPO = "facebook/wav2vec2-xlsr-53-espeak-cv-ft"
REVISION = "2c733782da5604684829819a5eb744c193fe9398"
FRAME_SECONDS = 0.02  # one model output per 320 samples


@dataclass(frozen=True)
class Phone:
    symbol: str  # IPA, as written by eSpeak
    time: float  # seconds from the start of the window


class PhonemeRecognizer:
    def __init__(self, device: str) -> None:
        from transformers import Wav2Vec2ForCTC

        log.info("Loading phoneme model %s (about 1.3 GB on first use)", REPO)
        vocab = json.loads(Path(hf_hub_download(REPO, "vocab.json", revision=REVISION)).read_text("utf-8"))
        self._symbols = {index: symbol for symbol, index in vocab.items()}
        self._model = Wav2Vec2ForCTC.from_pretrained(REPO, revision=REVISION).eval().to(device)
        self._device = device

    @torch.inference_mode()
    def recognize(self, audio: np.ndarray) -> list[Phone]:
        x = torch.from_numpy(audio).float().to(self._device)[None]
        x = (x - x.mean()) / torch.sqrt(x.var() + 1e-7)
        ids = self._model(x).logits[0].argmax(-1).cpu().tolist()
        return collapse(ids, self._symbols)


def collapse(ids: list[int], symbols: dict[int, str]) -> list[Phone]:
    """Greedy CTC decoding: merge repeats, drop blanks, keep the time of each first frame."""
    phones = []
    previous = None
    for frame, index in enumerate(ids):
        if index != previous:
            symbol = symbols.get(index, "")
            if symbol and not symbol.startswith("<"):
                phones.append(Phone(symbol, frame * FRAME_SECONDS))
        previous = index
    return phones
