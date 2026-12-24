"""Command line: `voice-origin run`, `check` and `file`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import wave
from functools import lru_cache

from .config import ConfigError, Settings, load_settings

log = logging.getLogger("voice_origin")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="voice-origin", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="start the Discord bot and the dashboard")
    commands.add_parser("check", help="check the configuration and libraries, and download the models")
    file_command = commands.add_parser("file", help="analyse a 16-bit WAV file of one consenting speaker")
    file_command.add_argument("path")
    arguments = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    for chatty in ("httpx", "faster_whisper"):
        logging.getLogger(chatty).setLevel(logging.WARNING)
    try:
        settings = load_settings()
        if arguments.command == "run":
            return asyncio.run(run(settings))
        if arguments.command == "check":
            return check(settings)
        return analyze_file(settings, arguments.path)
    except ConfigError as error:
        print(f"Configuration problem: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


async def run(settings: Settings) -> int:
    if not settings.discord_token:
        raise ConfigError("DISCORD_TOKEN is empty. Copy .env.example to .env and fill it in.")
    import discord

    from .dashboard import start_dashboard
    from .discord_bot.bot import OriginBot
    from .pipeline import AnalysisPipeline, Models
    from .session import SessionManager

    models = lru_cache(maxsize=1)(lambda: Models(settings))  # loaded once, on the first session
    sessions = SessionManager(lambda: AnalysisPipeline(models), settings.max_session_minutes)
    if settings.dashboard_host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("The dashboard has no login and will be reachable from other computers.")
    dashboard = await start_dashboard(sessions.snapshot, settings.dashboard_host, settings.dashboard_port)
    log.info("Dashboard: http://%s:%s", settings.dashboard_host, settings.dashboard_port)
    try:
        async with OriginBot(settings, sessions) as bot:
            await bot.start(settings.discord_token)
    except discord.LoginFailure:
        raise ConfigError("Discord rejected DISCORD_TOKEN. Reset the token and update .env.") from None
    finally:
        await dashboard.cleanup()
    return 0


def check(settings: Settings) -> int:
    import discord

    from .analysis.acoustic import MODELS, download
    from .pipeline import Models

    problems = []
    if not settings.discord_token:
        problems.append("DISCORD_TOKEN is empty (needed for `run`, not for `file`).")
    try:
        discord.opus.Decoder()
    except discord.opus.OpusNotLoaded:
        problems.append("libopus was not found. See the Install section of the README.")
    Models(settings)  # downloads and loads the speech and phoneme models
    if settings.enable_accent_models:
        for spec in MODELS:
            if settings.language in (None, *spec.languages):
                log.info("Downloading accent model %s", spec.repo)
                download(spec)
    for problem in problems:
        print(f"PROBLEM: {problem}")
    print("Not ready yet." if problems else "Everything is ready. Start with: voice-origin run")
    return 1 if problems else 0


def analyze_file(settings: Settings, path: str) -> int:
    """The same analysis as in a call, for trying things out without Discord."""
    from .audio import SAMPLE_RATE, SpeechSegmenter, load_wav
    from .pipeline import Analyzer, Models

    try:
        audio = load_wav(path)
    except (OSError, EOFError, ValueError, wave.Error) as error:
        print(f"Cannot read {path}: {error}", file=sys.stderr)
        return 1
    windows = []
    segmenter = SpeechSegmenter(windows.append, rate=SAMPLE_RATE)
    frame = SAMPLE_RATE // 50
    for start in range(0, len(audio), frame):
        segmenter.push(audio[start : start + frame], start / SAMPLE_RATE)
    segmenter.poll(float("inf"))
    if not windows:
        print("Too little speech in this file. At least 20 seconds is needed.", file=sys.stderr)
        return 1

    analyzer = Analyzer(Models(settings))
    for number, window in enumerate(windows, 1):
        log.info("Window %d of %d (%.1f s)", number, len(windows), window.seconds)
        estimate = analyzer.analyze(window.samples)
    print("\n" + estimate.to_text())
    return 0
