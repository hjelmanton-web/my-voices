"""Configuration, read from environment variables and an optional .env file."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """A setting is missing or invalid. The message is shown to the user as is."""


@dataclass(frozen=True)
class Settings:
    discord_token: str = ""
    guild_id: int | None = None
    max_session_minutes: int = 60
    whisper_model: str = "small"
    language: str | None = None
    focus_country: str | None = "GB"
    device: str = "auto"
    enable_accent_models: bool = True
    enable_phonemes: bool = True
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8765


def read_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. '#' starts a comment only at the start of a line."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_settings(env_file: Path = Path(".env"), environ: Mapping[str, str] | None = None) -> Settings:
    """Real environment variables win over the .env file."""
    values = {**read_env_file(env_file), **(os.environ if environ is None else environ)}

    def text(name: str, default: str = "") -> str:
        return values.get(name, "").strip() or default

    def integer(name: str, default: int, low: int, high: int) -> int:
        raw = text(name, str(default))
        try:
            number = int(raw)
        except ValueError:
            raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None
        if not low <= number <= high:
            raise ConfigError(f"{name} must be between {low} and {high}, got {number}")
        return number

    def boolean(name: str, default: bool) -> bool:
        raw = text(name, str(default)).lower()
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
        raise ConfigError(f"{name} must be true or false, got {raw!r}")

    device = text("DEVICE", "auto").lower()
    if device not in ("auto", "cpu", "cuda"):
        raise ConfigError(f"DEVICE must be auto, cpu or cuda, got {device!r}")

    # Not called LANGUAGE: Linux desktops set that one themselves, to values like "en_GB:en".
    language = text("SPEECH_LANGUAGE").lower() or None
    if language and not re.fullmatch(r"[a-z]{2,3}", language):
        raise ConfigError(f"SPEECH_LANGUAGE must be a code such as en or sv, got {language!r}")

    focus = text("FOCUS_COUNTRY", "GB").upper()
    if focus not in ("GB", "NONE"):
        raise ConfigError(f"FOCUS_COUNTRY must be GB or none, got {focus!r}")

    guild_id = None
    if text("DISCORD_GUILD_ID"):
        guild_id = integer("DISCORD_GUILD_ID", 0, 1, 2**64 - 1)

    return Settings(
        discord_token=text("DISCORD_TOKEN"),
        guild_id=guild_id,
        max_session_minutes=integer("MAX_SESSION_MINUTES", 60, 1, 24 * 60),
        whisper_model=text("WHISPER_MODEL", "small"),
        language=language,
        focus_country=None if focus == "NONE" else focus,
        device=device,
        enable_accent_models=boolean("ENABLE_ACCENT_MODELS", True),
        enable_phonemes=boolean("ENABLE_PHONEMES", True),
        dashboard_host=text("DASHBOARD_HOST", "127.0.0.1"),
        dashboard_port=integer("DASHBOARD_PORT", 8765, 1, 65535),
    )
