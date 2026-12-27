"""Everything that touches Windows: mouse, keyboard, screen capture, power."""
import ctypes
import json
import os
import re
import subprocess
import time
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path

import mss

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
WINDOW_CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
kernel32.SetThreadExecutionState.restype = wintypes.DWORD

KEYUP, UNICODE, EXTENDED, SCANCODE = 0x2, 0x4, 0x1, 0x8
# Games often read the key's position on the keyboard, not its letter.
GAME_KEYS = {"w": 0x11, "a": 0x1E, "s": 0x1F, "d": 0x20, "e": 0x12, "space": 0x39, "shift": 0x2A, "ctrl": 0x1D, "esc": 0x01, "q": 0x10, "r": 0x13, "f": 0x21, "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05}
BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
WHEEL, HWHEEL = 0x800, 0x1000
MODS = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
KEYS = {
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "backspace": 0x08, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "delete": 0x2E,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "win": 0x5B,
    "mute": 0xAD, "voldown": 0xAE, "volup": 0xAF,
    "next": 0xB0, "prev": 0xB1, "playpause": 0xB3,
    "discordcall": 0xDE,  # what Discord sees as Ctrl+', whatever the keyboard layout
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
EXTENDED_KEYS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B,
                 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}


def init():
    # Lets short waits be short; the default step of 16 ms makes video uneven.
    ctypes.WinDLL("winmm").timeBeginPeriod(1)
    hurry()
    # Without this, coordinates are wrong on screens with 125 %/150 % scaling.
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        user32.SetProcessDPIAware()


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, data=0):
    return INPUT(type=0, mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0))


def _vk(vk, up=False):
    flags = (KEYUP if up else 0) | (EXTENDED if vk in EXTENDED_KEYS else 0)
    return INPUT(type=1, ki=KEYBDINPUT(vk, 0, flags, 0, 0))


def move(x, y):
    user32.SetCursorPos(int(x), int(y))


def move_by(dx, dy):
    """Real mouse movement, which 3D games need for looking around."""
    _send(INPUT(type=0, mi=MOUSEINPUT(dx, dy, 0, 0x1, 0, 0)))


def game_key(name, down):
    scan = GAME_KEYS[name]
    # Windows goes by the scan code here and ignores the virtual key; older Wine needs the latter.
    _send(INPUT(type=1, ki=KEYBDINPUT(user32.MapVirtualKeyW(scan, 1), scan,
                                      SCANCODE | (0 if down else KEYUP), 0, 0)))


def button(name, down):
    _send(_mouse(BUTTONS[name][0 if down else 1]))


def scroll(dx, dy):
    if dy:
        _send(_mouse(WHEEL, dy))
    if dx:
        _send(_mouse(HWHEEL, dx))


def press(key, mods=()):
    """Press a named key or a single character, with modifiers held."""
    held = [MODS[m] for m in mods]
    if key in KEYS:
        vk = KEYS[key]
    elif len(key) == 1:
        scan = user32.VkKeyScanW(key.lower())
        if scan == -1:
            raise ValueError(f"unknown key {key!r}")
        vk = scan & 0xFF
    else:
        raise ValueError(f"unknown key {key!r}")
    _send(*[_vk(m) for m in held], _vk(vk), _vk(vk, True), *[_vk(m, True) for m in reversed(held)])


def type_text(text):
    text = text.replace("\r\n", "\n")
    for ch in text:
        if ch in "\n\t":
            press("enter" if ch == "\n" else "tab")
            continue
        raw = ch.encode("utf-16-le")
        for i in range(0, len(raw), 2):
            unit = int.from_bytes(raw[i:i + 2], "little")
            _send(INPUT(type=1, ki=KEYBDINPUT(0, unit, UNICODE, 0, 0)),
                  INPUT(type=1, ki=KEYBDINPUT(0, unit, UNICODE | KEYUP, 0, 0)))


def cursor():
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def is_locked():
    """True on the lock screen, the sign-in screen and Windows' admin prompts."""
    desk = user32.OpenInputDesktop(0, False, 0x0100)
    if not desk:
        return True
    user32.CloseDesktop(desk)
    return False


def _soundcard():
    """Importing soundcard sets up COM for the thread that does it. Every other one needs it too."""
    import soundcard
    ctypes.windll.ole32.CoInitializeEx(None, 0)
    return soundcard


def record_sound(rate, frames):
    """Yields what the speakers play, as 16-bit stereo. Follows changes of the default speaker."""
    import numpy
    soundcard = _soundcard()
    while True:
        speaker = soundcard.default_speaker()
        loopback = soundcard.get_microphone(speaker.id, include_loopback=True)
        with loopback.recorder(rate, channels=2, blocksize=frames * 5) as recorder:
            check = time.monotonic() + 2
            while True:
                data = numpy.clip(recorder.record(frames), -1, 1)
                yield (data * 32767).astype("<i2").tobytes()
                if time.monotonic() > check:
                    check = time.monotonic() + 2
                    if soundcard.default_speaker().id != speaker.id:
                        break


CABLE = "VB-Audio Virtual Cable"


def cable():
    """The two ends of VB-CABLE, and whether the PC's own sound goes there. None if it isn't installed."""
    soundcard = _soundcard()

    def end(devices, name):
        found = [d for d in devices if CABLE in d.name]
        return next((d.id for d in found if d.name.startswith(name)), found[0].id if found else None)
    speaker, mic = end(soundcard.all_speakers(), "CABLE Input"), end(soundcard.all_microphones(), "CABLE Output")
    if not speaker or not mic:
        return None
    try:
        loud = CABLE in soundcard.default_speaker().name
    except RuntimeError:  # there is no speaker
        loud = False
    return {"speaker": speaker, "mic": mic, "loud": loud}


def play_voice(speaker, rate, next_piece, started):
    """Plays 16-bit mono pieces on that speaker until next_piece() returns None."""
    import numpy
    with _soundcard().get_speaker(speaker).player(rate, channels=2, blocksize=rate // 10) as player:
        started()
        while (piece := next_piece()) is not None:
            player.play(numpy.frombuffer(piece, "<i2").astype("float32") / 32768)


class Com:
    """A COM object whose methods are called by their number in its table."""

    def __init__(self, kind, interface):
        self.at = ctypes.c_void_p()
        ole32 = ctypes.OleDLL("ole32")
        ids = [(ctypes.c_byte * 16)() for _ in range(2)]
        for text, into in zip((kind, interface), ids):
            ole32.CLSIDFromString(ctypes.c_wchar_p(text), into)
        ole32.CoCreateInstance(ids[0], None, 23, ids[1], ctypes.byref(self.at))

    def call(self, number, *args):
        """Raises OSError if it fails."""
        call_com(self.at, number, *args)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        release_com(self.at)


def call_com(at, number, *args):
    table = ctypes.cast(at, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *(type(a) for a in args))(table[number])(at, *args)


def release_com(at):
    table = ctypes.cast(at, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(at)


def default_mics():
    """The id of the default microphone for each of Windows' three uses, None where there is none."""
    _soundcard()
    found = []
    with Com("{BCDE0395-E52F-467C-8E3D-C4579291692E}", "{A95664D2-9614-4F35-A746-DE8DB63617E6}") as devices:
        for use in range(3):
            device, name = ctypes.c_void_p(), ctypes.c_void_p()
            try:
                devices.call(4, ctypes.c_int(1), ctypes.c_int(use), ctypes.pointer(device))
            except OSError:
                found.append(None)
                continue
            try:
                call_com(device, 5, ctypes.pointer(name))
                found.append(ctypes.wstring_at(name.value))
                ctypes.windll.ole32.CoTaskMemFree(name)
            finally:
                release_com(device)
    return found


def set_default_mics(ids):
    """One id for each of the three uses, None to leave it as it is. Raises OSError.

    Windows has no official way to do this. This one is what other programs that switch sound devices use."""
    _soundcard()
    with Com("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}", "{F8679F50-850A-41CF-9C72-430F290290C8}") as settings:
        for use, name in enumerate(ids):
            if name:
                settings.call(13, ctypes.c_wchar_p(name), ctypes.c_int(use))


def lock():
    user32.LockWorkStation()


def launch(target):
    os.startfile(target)


def power(how):
    if how == "lock":
        lock()
    elif how == "sleep":
        ctypes.windll.powrprof.SetSuspendState(False, False, False)
    else:  # programs get to ask about unsaved work
        subprocess.run(["shutdown", {"off": "/s", "restart": "/r"}[how], "/t", "5"], check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)


def _title(window):
    text = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(window, text, 512)
    return text.value


def _program(window):
    """The file name of the program that has the window."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid)
    if not process:
        return ""
    path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    found = kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
    kernel32.CloseHandle(process)
    return os.path.basename(path.value) if found else ""


def front_window():
    """(program, title) of the window in use."""
    window = user32.GetForegroundWindow()
    return (_program(window), _title(window)) if window else ("", "")


def focus(programs):
    """Bring one of the programs' windows to the front. False if none has a window."""
    found = []

    @WINDOW_CALLBACK
    def look(window, _):
        if user32.IsWindowVisible(window) and _title(window) and _program(window).lower() in programs:
            found.append(window)
        return not found
    user32.EnumWindows(look, 0)
    if not found:
        return False
    if user32.GetForegroundWindow() != found[0]:
        if user32.IsIconic(found[0]):
            user32.ShowWindow(found[0], 9)
        # Windows only lets the program with the latest input change the window in front.
        # 0xFF is a key that doesn't exist, so nothing else reacts to it.
        _send(_vk(0xFF), _vk(0xFF, True))
        user32.SetForegroundWindow(found[0])
    return True


def apps():
    """{name: what to launch} for the programs and games on this PC."""
    found = {}
    env = os.environ.get
    places = [os.path.join(p, r"Microsoft\Windows\Start Menu\Programs") for p in (env("ProgramData"), env("APPDATA")) if p]
    places += [os.path.join(p, "Desktop") for p in (env("PUBLIC"), env("USERPROFILE")) if p]
    for place in [*places, folders().get("Skrivbord", "")]:
        for folder, _, names in os.walk(place) if place else ():
            for name in names:
                base, kind = os.path.splitext(name)
                if kind.lower() in (".lnk", ".url"):
                    found.setdefault(base, os.path.join(folder, name))
    try:  # also has the programs from Microsoft Store
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                             capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        listed = json.loads(out.decode("utf-8", "replace") or "[]")
        for app in listed if isinstance(listed, list) else [listed]:
            found.setdefault(app["Name"], "shell:AppsFolder\\" + app["AppID"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        pass
    found.update({name: f"steam://rungameid/{number}" for name, number in _steam_games() if name not in found})
    skip = ("uninstall", "avinstallera", "readme", "manual", "website", "release notes")
    return {name: target for name, target in found.items() if not any(s in name.lower() for s in skip)}


def _steam_games():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as steam:
            home = Path(winreg.QueryValueEx(steam, "SteamPath")[0])
        text = (home / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace")
        libraries = {home, *(Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"(.+?)"', text))}
        for library in libraries:
            for file in (library / "steamapps").glob("appmanifest_*.acf"):
                name = re.search(r'"name"\s+"(.+?)"', file.read_text("utf-8", "replace"))
                if name and "redistributable" not in name[1].lower():
                    yield name[1], file.stem.split("_")[1]
    except OSError:
        pass


def keep_awake(display=False):
    # Lasts as long as the calling thread lives; call from the main thread.
    kernel32.SetThreadExecutionState(0x80000000 | 0x1 | (0x2 if display else 0))


def wake_display():
    _send(INPUT(type=0, mi=MOUSEINPUT(1, 0, 0, 0x1, 0, 0)))
    _send(INPUT(type=0, mi=MOUSEINPUT(-1, 0, 0, 0x1, 0, 0)))


def folders():
    """The user's own folders, also when OneDrive has moved them."""
    found = {}
    for name, guid in (("Skrivbord", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
                       ("Hämtade filer", "374DE290-123F-4565-9164-39C4925E467B"),
                       ("Dokument", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
                       ("Bilder", "33E28130-4E1E-4676-835A-98395C3BC3BB"),
                       ("Videor", "18989B1D-99B5-455B-841C-AB7C74E4DDFC"),
                       ("Musik", "4BD8D571-6D19-48D3-BE97-422220080E43")):
        path = ctypes.c_wchar_p()
        code = uuid.UUID(guid).bytes_le
        if ctypes.windll.shell32.SHGetKnownFolderPath(code, 0, None, ctypes.byref(path)) == 0:
            if os.path.isdir(path.value):
                found[name] = path.value
        ctypes.windll.ole32.CoTaskMemFree(path)
    return found


def browsers():
    """Browsers that can share the screen. Edge comes with Windows."""
    places = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    names = (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe")
    return [path for name in names for path in
            [next((p for p in (os.path.join(d, name) for d in places if d) if os.path.exists(p)), None)] if path]


def quiet_start():
    """Popen arguments: start minimised, without taking over from what is in use."""
    info = subprocess.STARTUPINFO()
    info.dwFlags, info.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 7  # SW_SHOWMINNOACTIVE
    return {"startupinfo": info}


class PROCESSENTRY(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD),
                ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]


def _family(pid):
    """The process and everything it has started, and so on."""
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel32.CreateToolhelp32Snapshot(2, 0))
    entry, children = PROCESSENTRY(size=ctypes.sizeof(PROCESSENTRY)), {}
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        children.setdefault(entry.parent, []).append(entry.pid)
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    found = [pid]
    for p in found:
        found += [c for c in children.get(p, ()) if c not in found]
    return found


def hurry(pid=None):
    """Keep Windows from slowing down a program and its helpers when a game is in front."""
    for p in _family(pid) if pid else [os.getpid()]:
        process = wintypes.HANDLE(kernel32.OpenProcess(0x1200, False, p))  # set and query information
        if not process:
            continue
        kernel32.SetPriorityClass(process, 0x8000)  # above normal
        # No power saving, and exact timers, also when the window is minimised.
        state = (wintypes.ULONG * 3)(1, 1 | 4, 0)
        if not kernel32.SetProcessInformation(process, 4, state, ctypes.sizeof(state)):
            state = (wintypes.ULONG * 3)(1, 1, 0)  # Windows 10 doesn't have the timers part
            kernel32.SetProcessInformation(process, 4, state, ctypes.sizeof(state))
        # On the graphics card too: high if Windows allows it, or else above normal.
        prioritise = getattr(ctypes.windll.gdi32, "D3DKMTSetProcessSchedulingPriorityClass", None)
        if prioritise and prioritise(process, 4) != 0:
            prioritise(process, 3)
        kernel32.CloseHandle(process)


def tuck_away(title):
    """Minimise the window with this title."""
    @WINDOW_CALLBACK
    def look(window, _):
        text = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(window, text, 200)
        if text.value.startswith(title) and user32.IsWindowVisible(window) and not user32.IsIconic(window):
            user32.ShowWindow(window, 7)
        return True
    user32.EnumWindows(look, 0)


class MONITORINFOEX(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


class DISPLAY_DEVICE(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32), ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD), ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


def screen_order(monitors):
    """For each screen, its place in the order that browsers use, which is that of the display adapters."""
    devices, i = [], 0
    while True:
        device = DISPLAY_DEVICE(cb=ctypes.sizeof(DISPLAY_DEVICE))
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(device), 0):
            break
        if device.StateFlags & 1:
            devices.append(device.DeviceName)
        i += 1
    order = []
    for m in monitors:
        info = MONITORINFOEX(cbSize=ctypes.sizeof(MONITORINFOEX))
        middle = wintypes.POINT(m["left"] + m["width"] // 2, m["top"] + m["height"] // 2)
        user32.GetMonitorInfoW(ctypes.c_void_p(user32.MonitorFromPoint(middle, 2)), ctypes.byref(info))
        order.append(devices.index(info.szDevice) if info.szDevice in devices else len(order))
    return order if sorted(order) == list(range(len(monitors))) else list(range(len(monitors)))


class Screen:
    """Screen capture. Use one instance from one thread only."""

    def __init__(self):
        self.sct = None
        self.layout = None

    def _layout(self):
        return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79, 80))

    def monitors(self):
        layout = self._layout()
        if self.sct is None or layout != self.layout:  # screens plugged in or removed
            self.close()
            self.sct = mss.MSS()
            self.layout = layout
        return [{k: m[k] for k in ("left", "top", "width", "height")} for m in self.sct.monitors[1:]]

    def shot(self, monitor):
        """(width, height, pixels as BGRA bytes)"""
        shot = self.sct.grab(monitor)
        return shot.width, shot.height, bytes(shot.raw)

    def close(self):
        if self.sct:
            self.sct.close()
        self.sct = None


def click(name, count=1):
    for i in range(count):
        if i:
            time.sleep(0.03)
        button(name, True)
        button(name, False)
