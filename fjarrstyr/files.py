"""Files to and from the phone: uploads to Downloads, and downloads from the user's own folders."""
import asyncio
import re
import shutil
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

SPARE = 500 * 1024 * 1024  # always leave this much of the disk free
MOST = 500  # shown in one folder
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)


def safe_name(name):
    """A name that Windows accepts, without any folder."""
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", re.split(r"[\\/]", str(name))[-1]).strip().rstrip(". ")
    if RESERVED.fullmatch(name):
        name = "_" + name
    if len(name) > 150:
        end = Path(name).suffix[:20]
        name = name[:150 - len(end)] + end
    return name or "fil"


def inside(root, path):
    """The full path of something in the folder `root`, or ValueError if it would be elsewhere."""
    parts = [p for p in path.split("/") if p]
    if any(p in (".", "..") or re.search(r'[\\:\x00]', p) for p in parts):
        raise ValueError("bad path")
    root = Path(root).resolve()
    full = root.joinpath(*parts).resolve()  # also follows links, which may lead out
    if not full.is_relative_to(root):
        raise ValueError("outside")
    return full


def hidden(entry):
    return entry.name.startswith(".") or entry.name.lower() == "desktop.ini" \
        or bool(getattr(entry.stat(), "st_file_attributes", 0) & 0x6)


def contents(folder):
    folders, files = [], []
    for entry in folder.iterdir():
        try:
            if hidden(entry):
                continue
            if entry.is_dir():
                folders.append(entry.name)
            elif entry.is_file():
                s = entry.stat()
                files.append((s.st_mtime, entry.name, s.st_size))
        except OSError:
            continue  # not allowed to look at this one
    files.sort(reverse=True)
    return {"folders": sorted(folders, key=str.lower)[:MOST],
            "files": [{"name": n, "size": size} for _, n, size in files[:MOST]],
            "more": max(len(files), len(folders)) > MOST}


def free_name(folder, name):
    """Never replace a file that is already there."""
    path, n = folder / name, 2
    while path.exists():
        path = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return path


class Files:
    def __init__(self, folders):
        self.folders = folders  # function that gives {name: path}

    def find(self, request):
        """The path asked for, as folder name and path within it."""
        root = (self.folders() or {}).get(request.query.get("folder"))
        if root is None:
            raise web.HTTPNotFound()
        try:
            return inside(root, request.query.get("path", ""))
        except (ValueError, OSError):
            raise web.HTTPNotFound()

    async def list(self, request):
        if "folder" not in request.query:
            return web.json_response({"folders": list(self.folders() or {}), "files": [], "more": False})
        path = self.find(request)
        try:
            return web.json_response(await asyncio.to_thread(contents, path))
        except OSError:
            raise web.HTTPNotFound()

    async def get(self, request):
        path = self.find(request)
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, chunk_size=256 * 1024, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(path.name)}"})

    async def receive(self, request):
        folder = Path(self.folders()["Hämtade filer"])
        name = safe_name(request.query.get("name", ""))
        size = request.content_length
        if size is None:
            raise web.HTTPLengthRequired()
        if size > shutil.disk_usage(folder).free - SPARE:
            raise web.HTTPInsufficientStorage()
        part = free_name(folder, name + ".del")
        done = 0
        try:
            with part.open("xb") as f:
                async for chunk in request.content.iter_chunked(256 * 1024):
                    done += len(chunk)
                    await asyncio.to_thread(f.write, chunk)
            if done != size:
                raise ConnectionError("cut off")
            target = free_name(folder, name)
            part.rename(target)
        except BaseException:  # the phone went away: leave no half file
            part.unlink(missing_ok=True)
            raise
        return web.json_response({"name": target.name})
