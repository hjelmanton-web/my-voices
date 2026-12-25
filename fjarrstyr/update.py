"""Fetches new versions from GitHub when the phone asks for it.

The phone may be the only way to reach this PC, so a new version is tried out before it takes
over, and Starta.bat goes back to the old one if the new one doesn't start.
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "hjelmanton-web/my-voices"
BRANCHES = "ccr-ed8e48cf-f4a35s", "main"
FOLDER = "fjarrstyr"
RESTART = 42  # exit code that makes Starta.bat start again
LIMIT = 300 * 1024 * 1024
SKIP = "tests/", "android/"


def installed(folder=HERE):
    return json.loads((Path(folder) / "version.json").read_text(encoding="utf-8"))


def fetch(url, target=None):
    """The contents, or saved to the file `target`."""
    request = urllib.request.Request(url, headers={"User-Agent": "fjarrstyr", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        if target is None:
            return answer.read(100_000)
        done = 0
        with open(target, "wb") as f:
            while chunk := answer.read(256 * 1024):
                done += len(chunk)
                if done > LIMIT:
                    raise ValueError("för stor fil")
                f.write(chunk)


def newest():
    """(version information, branch) of the newest version on GitHub."""
    for branch in BRANCHES:
        try:
            text = fetch(f"https://raw.githubusercontent.com/{REPO}/{branch}/{FOLDER}/version.json")
            return json.loads(text), branch
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    raise ValueError("ingen version hittades")


def unpack(archive, target):
    """Only our own folder, and never outside `target`."""
    target = Path(target).resolve()
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            parts = item.filename.split("/", 2)
            if item.is_dir() or len(parts) < 3 or parts[1] != FOLDER or parts[2].startswith(SKIP):
                continue
            path = (target / parts[2]).resolve()
            if not path.is_relative_to(target):
                raise ValueError("konstig zip-fil")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read(item))


def run(*command, cwd=None):
    done = subprocess.run([str(c) for c in command], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        lines = (done.stderr or done.stdout).decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"felkod {done.returncode}")


def venv_python(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def prepare(data, branch, current):
    """Everything that can fail, done while the old version is still running."""
    new, venv = data / "ny", data / "venv-ny"
    for old in (new, venv):
        shutil.rmtree(old, ignore_errors=True)
    archive = data / "ny.zip"
    fetch(f"https://codeload.github.com/{REPO}/zip/refs/heads/{branch}", archive)
    unpack(archive, new)
    archive.unlink()
    if installed(new)["version"] <= current:
        raise ValueError("den nya versionen är inte klar än, försök igen om en stund")
    python = sys.executable
    if (new / "requirements.txt").read_bytes() != (HERE / "requirements.txt").read_bytes():
        # New libraries can't replace those in use, so they get a place of their own.
        run(sys.executable, "-m", "venv", venv)
        python = venv_python(venv)
        run(python, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", new / "requirements.txt")
    run(python, "server.py", "--prova", cwd=new)
    return new, venv


def take_over(data, new, venv):
    """Save the old files, then replace them. Starta.bat does the rest."""
    old = data / "forra"
    shutil.rmtree(old, ignore_errors=True)
    names = [p.relative_to(new) for p in new.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    for name in names:
        if (HERE / name).exists():
            (old / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(HERE / name, old / name)
    (data / "uppdaterad.txt").write_text(str(installed(new)["version"]))  # removed when the new version works
    if venv.exists():
        shutil.copyfile(new / "requirements.txt", data / "requirements.txt")
        (venv / "klar.txt").write_text("ok")
    for name in names:
        (HERE / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(new / name, HERE / name)


def settle(data):
    """The new version works: forget the old one."""
    (data / "uppdaterad.txt").unlink(missing_ok=True)
    for name in ("ny", "forra", "venv-forra"):
        shutil.rmtree(data / name, ignore_errors=True)


def failed_version(data):
    """Starta.bat leaves this when a new version did not start."""
    try:
        return int((data / "misslyckad.txt").read_text())
    except (OSError, ValueError):
        return 0


class Updater:
    def __init__(self, data, tell):
        self.data, self.tell = data, tell  # tell: called with what the phones should show
        self.current = installed()["version"]
        # Only Starta.bat can start us again.
        self.possible = os.environ.get("FJARRSTYR_START") == "1"
        self.failed = failed_version(data)
        self.latest, self.news, self.branch = self.current, "", None
        self.busy, self.note = False, ""
        self.restart = asyncio.Event()
        self.turn, self.settled = asyncio.Lock(), False

    def state(self):
        return {"t": "update", "current": self.current, "latest": self.latest, "news": self.news,
                "possible": self.possible, "busy": self.busy, "note": self.note}

    def show(self, note, busy):
        self.note, self.busy = note, busy
        self.tell(self.state())

    async def check(self):
        info, self.branch = await asyncio.to_thread(newest)
        self.latest, self.news = int(info["version"]), str(info.get("news", ""))[:500]
        if self.current < self.latest <= self.failed:  # don't offer it again
            self.latest = self.current

    async def look(self, asked=False):
        """Is there something new? Quiet about problems unless someone asked."""
        if self.busy:
            return
        try:
            await self.check()
        except Exception as e:
            if asked:
                self.show(f"Det gick inte att söka: {e}", False)
            return
        note = "Du har den senaste versionen."
        if self.failed > self.current:
            note = f"Version {self.failed} startade inte på den här datorn, så version {self.current} används tills nästa kommer."
        self.show("" if self.latest > self.current or not asked else note, False)

    async def install(self):
        if self.busy or not self.possible:
            return
        self.show("Hämtar och provar den nya versionen. Det kan ta några minuter…", True)
        try:
            await self.check()
            await self.settle()
            new, venv = await asyncio.to_thread(prepare, self.data, self.branch, self.current)
            await asyncio.to_thread(take_over, self.data, new, venv)
        except Exception as e:
            print("Uppdateringen gick inte, den gamla versionen används:", repr(e), flush=True)
            self.show(f"Uppdateringen gick inte, den gamla versionen används: {e}", False)
            return
        self.show("Startar om…", True)
        print("  Startar om med den nya versionen.", flush=True)
        await asyncio.sleep(0.5)
        self.restart.set()

    async def settle(self):
        """Once, and never while the next version is being prepared in the same place."""
        async with self.turn:
            if not self.settled:
                self.settled = True
                await asyncio.to_thread(settle, self.data)

    async def follow(self):
        await asyncio.sleep(15)
        await self.settle()
        while True:
            await self.look()
            await asyncio.sleep(6 * 3600)
