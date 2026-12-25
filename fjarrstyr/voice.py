"""Voice commands: fixed phrases in Swedish and English, and the user's own.

The phone turns the speech into text. Nothing here guesses: what isn't a known command does nothing.
"""
import json
import re
from difflib import SequenceMatcher
from urllib.parse import quote_plus

MAX_PHRASES = 100
CLOSE = 0.8  # how alike an own phrase or a program's name must be
FILLER = re.compile(r"^(?:(?:hey|hej|ok|okej|okay|snälla|please|can you|could you|kan du|computer|datorn?)[ ,]+)+|"
                    r"(?:[ ,]+(?:please|tack|snälla|thanks|thank you))+$", re.I)
THE_PC = r"(?: (?:the |my )?(?:computer|pc|datorn|dator|pcn|pc:n))"
WINDOW = r"(?:the |this |det här )?(?:window|program|app|fönstret|programmet|appen|fönster|this|it|den|det)"


def key(name, *mods, times=1):
    return {"t": "key", "key": name, "mods": list(mods), "times": times}


def search(what, site="google"):
    base = "https://www.youtube.com/results?search_query=" if site.lower() == "youtube" else "https://www.google.com/search?q="
    return {"t": "web", "url": base + quote_plus(what)}


def volume(percent):
    # Every press is 2 %. Down to nothing first, as the volume now isn't known.
    return [key("voldown", times=50), key("volup", times=min(int(percent), 100) // 2)]


KEY_NAMES = {
    "enter": "enter", "retur": "enter", "return": "enter", "escape": "esc", "esc": "esc", "tab": "tab", "tabb": "tab",
    "space": "space", "mellanslag": "space", "spacebar": "space", "backspace": "backspace", "delete": "delete",
    "up": "up", "upp": "up", "down": "down", "ner": "down", "ned": "down", "left": "left", "vänster": "left",
    "right": "right", "höger": "right", "home": "home", "end": "end", "f11": "f11", "f5": "f5",
}
SOFT = r"(?:the |my |a |an |en |ett )?"
COMMANDS = [(re.compile(pattern, re.I), note, steps) for pattern, note, steps in (
    # What can't be undone comes first, so that "starta om datorn" never looks for a program called "om datorn".
    (rf"(?:shut ?down|turn off|power off|stäng av|stäng ner){THE_PC}|shut ?down", "Stänger av datorn", lambda m: [{"t": "power", "how": "off"}]),
    (rf"(?:restart|reboot|starta om){THE_PC}|restart|reboot|starta om", "Startar om datorn", lambda m: [{"t": "power", "how": "restart"}]),
    (rf"(?:put{THE_PC} to sleep|sleep{THE_PC}?|försätt{THE_PC} i viloläge|viloläge)", "Försätter datorn i viloläge", lambda m: [{"t": "power", "how": "sleep"}]),
    (rf"(?:lock|lås){THE_PC}", "Låser datorn", lambda m: [{"t": "power", "how": "lock"}]),

    (r"(?:call|ring|ring upp|ring till) (?P<x>.+?)(?: (?:on|in|på|i|via) (?:discord|disord|this chord))?", "Ringer {x} på Discord", lambda m: [{"t": "call", "name": m["x"]}]),

    (r"(?:volume|volym|volymen|set (?:the )?volume to|sätt volymen (?:på|till)|volym(?:en)? till) (?P<x>\d{1,3}) ?(?:%|percent|procent)?", "Volym {x} %", lambda m: volume(m["x"])),
    (r"(?:volume up|louder|turn (?:it|the (?:volume|sound)) up|turn up (?:the )?(?:volume|sound)|höj|höj (?:volymen|ljudet)|högre)", "Höjer ljudet", lambda m: [key("volup", times=5)]),
    (r"(?:volume down|quieter|turn (?:it|the (?:volume|sound)) down|turn down (?:the )?(?:volume|sound)|sänk|sänk (?:volymen|ljudet)|lägre)", "Sänker ljudet", lambda m: [key("voldown", times=5)]),
    (rf"(?:unmute|sound on|turn on (?:the )?sound|sätt på ljudet|ljud på){THE_PC}?", "Sätter på ljudet", lambda m: [key("volup")]),
    (rf"(?:mute|sound off|turn off (?:the )?sound|tyst|stäng av ljudet|ljud av){THE_PC}?", "Slår av eller på ljudet", lambda m: [key("mute")]),
    (r"(?:pause|play|resume|stop|pausa|paus|spela|fortsätt|stoppa)(?: (?:the )?(?:music|video|song|musiken|musik|videon|låten))?", "Spela eller pausa", lambda m: [key("playpause")]),
    (r"(?:next|skip|nästa|hoppa över)(?: (?:the |this )?(?:song|track|video|låt|låten|spår))?", "Nästa låt", lambda m: [key("next")]),
    (r"(?:previous|last|förra|föregående)(?: (?:song|track|video|låt|låten|spår))?", "Förra låten", lambda m: [key("prev")]),

    (r"(?:switch|change|swap|other|next|byt|andra|nästa) (?:the )?(?:screen|screens|monitor|display|skärm|skärmen)", "Byter skärm", lambda m: [{"t": "swap"}]),
    (rf"(?:close|stäng) {WINDOW}", "Stänger fönstret", lambda m: [key("f4", "alt")]),
    (rf"(?:minimi[sz]e|minimera)(?: {WINDOW})?", "Minimerar", lambda m: [key("down", "win", times=2)]),
    (rf"(?:maximi[sz]e|maximera)(?: {WINDOW})?", "Maximerar", lambda m: [key("up", "win")]),
    (r"(?:switch|change|next|byt|nästa) (?:window|windows|app|program|fönster)", "Byter fönster", lambda m: [key("tab", "alt")]),
    (r"(?:show |go to |visa |gå till )?(?:the )?(?:desktop|skrivbordet)", "Visar skrivbordet", lambda m: [key("d", "win")]),
    (r"(?:full ?screen|helskärm)", "Helskärm", lambda m: [key("f11")]),
    (r"(?:open |öppna )?(?:the )?(?:start ?menu|startmenyn)", "Öppnar startmenyn", lambda m: [key("win")]),
    (r"(?:open )?(?:a )?new tab|(?:öppna )?(?:en )?ny flik", "Ny flik", lambda m: [key("t", "ctrl")]),
    (r"close (?:the |this )?tab|stäng (?:den här )?fliken", "Stänger fliken", lambda m: [key("w", "ctrl")]),
    (r"next tab|nästa flik|byt flik|switch tab", "Nästa flik", lambda m: [key("tab", "ctrl")]),
    (r"go back|back|gå tillbaka|bakåt|tillbaka", "Går tillbaka", lambda m: [key("left", "alt")]),
    (r"refresh|reload|ladda om|uppdatera sidan", "Laddar om", lambda m: [key("f5")]),
    (r"copy|copy that|copy this|kopiera", "Kopierar", lambda m: [key("c", "ctrl")]),
    (r"paste|paste that|paste it|klistra in", "Klistrar in", lambda m: [key("v", "ctrl")]),
    (r"cut|klipp ut", "Klipper ut", lambda m: [key("x", "ctrl")]),
    (r"undo|undo that|ångra", "Ångrar", lambda m: [key("z", "ctrl")]),
    (r"select all|markera allt", "Markerar allt", lambda m: [key("a", "ctrl")]),
    (r"save|save it|save this|spara", "Sparar", lambda m: [key("s", "ctrl")]),
    (r"scroll down|scrolla ner|scrolla ned|scrolla nedåt", "Scrollar ner", lambda m: [{"t": "scroll", "dy": -600}]),
    (r"scroll up|scrolla upp|scrolla uppåt", "Scrollar upp", lambda m: [{"t": "scroll", "dy": 600}]),
    (r"right click|högerklicka?", "Högerklickar", lambda m: [{"t": "click", "button": "right"}]),
    (r"double click|dubbelklicka?", "Dubbelklickar", lambda m: [{"t": "click"}, {"t": "click"}]),
    (r"click|left click|klicka?|vänsterklicka?", "Klickar", lambda m: [{"t": "click"}]),
    (rf"(?:press|hit|tryck|tryck på) (?P<x>{'|'.join(KEY_NAMES)})(?: key| tangenten)?", "Trycker {x}", lambda m: [key(KEY_NAMES[m["x"].lower()])]),

    (r"(?:type|write|skriv) (?P<x>.+?) (?:and|och) (?:press|hit|then press|tryck|tryck på|skicka|send)(?: enter| retur)?", "Skriver: {x}", lambda m: [{"t": "text", "text": m["x"]}, key("enter")]),
    (r"(?:type|write|skriv) (?P<x>.+)", "Skriver: {x}", lambda m: [{"t": "text", "text": m["x"]}]),

    (r"(?:search|sök)(?: on| in| på)? (?P<s>youtube|google)(?: for| efter)? (?P<x>.+)", "Söker efter {x}", lambda m: [search(m["x"], m["s"])]),
    (r"(?:search(?: for)?|look up|find|sök(?: efter)?|play|spela) (?P<x>.+?) (?:on|in|på) (?P<s>youtube|google)", "Söker efter {x}", lambda m: [search(m["x"], m["s"])]),
    (r"(?:search(?: for)?|look up|google|googla(?: efter)?|sök(?: efter| på)?) (?P<x>.+)", "Söker efter {x}", lambda m: [search(m["x"])]),
    (rf"(?:open|start|launch|run|go to|play|öppna|starta|kör|gå till|spela) (?:up )?{SOFT}(?P<x>.+)", "Öppnar {x}", lambda m: [{"t": "open", "name": m["x"]}]),
)]
PLACES = {  # also understood after "open", if the PC has no program with that name
    "youtube": "https://www.youtube.com", "google": "https://www.google.com", "netflix": "https://www.netflix.com",
    "twitch": "https://www.twitch.tv", "gmail": "https://mail.google.com", "google maps": "https://maps.google.com",
    "reddit": "https://www.reddit.com", "facebook": "https://www.facebook.com", "instagram": "https://www.instagram.com",
    "tiktok": "https://www.tiktok.com", "whatsapp": "https://web.whatsapp.com", "discord": "https://discord.com/app",
    "settings": "ms-settings:", "inställningar": "ms-settings:", "calculator": "calc.exe", "kalkylatorn": "calc.exe",
    "notepad": "notepad.exe", "anteckningar": "notepad.exe", "task manager": "taskmgr.exe", "aktivitetshanteraren": "taskmgr.exe",
    "browser": "https://www.google.com", "webbläsaren": "https://www.google.com", "explorer": "explorer.exe",
    "file explorer": "explorer.exe", "utforskaren": "explorer.exe",
}
FOLDERS = {"desktop folder": "Skrivbord", "downloads": "Hämtade filer", "hämtade filer": "Hämtade filer", "documents": "Dokument",
           "dokument": "Dokument", "pictures": "Bilder", "photos": "Bilder", "bilder": "Bilder", "videos": "Videor",
           "videor": "Videor", "music folder": "Musik", "musikmappen": "Musik"}
ASK = {
    "off": "Stänga av datorn? Du kan inte starta den från mobilen.",
    "restart": "Starta om datorn? Någon måste logga in på plats innan du kan styra den igen.",
    "sleep": "Försätta datorn i viloläge? Du kan inte väcka den från mobilen.",
    "lock": "Låsa datorn? Du kan inte låsa upp den från mobilen.",
}


def clean(text):
    text = re.sub(r"\s+", " ", str(text)).strip(" .!?,\"”“")
    while (shorter := FILLER.sub("", text).strip(" .!?,")) != text and shorter:
        text = shorter
    return text


def plain(text):
    """For comparing: only letters and digits, in lower case."""
    return " ".join(re.findall(r"\w+", str(text).lower()))


def parse(text):
    """(what to tell the user, steps) for a fixed command, or None."""
    text = clean(text)
    for pattern, note, steps in COMMANDS:
        if m := pattern.fullmatch(text):
            return note.format(**m.groupdict()), steps(m)
    return None


def find(name, choices):
    """The key in `choices` that is meant by `name`, or None."""
    wanted, best = plain(name), None
    if not wanted:
        return None
    for choice in choices:
        have = plain(choice)
        if not have:
            continue
        if have == wanted or have.replace(" ", "") == wanted.replace(" ", ""):
            return choice
        if len(wanted) > 2 and set(wanted.split()) <= set(have.split()):
            score = 0.95 - len(have) / 1000  # "word" is Microsoft Word, the shortest name wins
        else:
            score = SequenceMatcher(None, wanted, have).ratio()
        if score >= CLOSE and (best is None or score > best[0]):
            best = score, choice
    return best and best[1]


class Phrases:
    """The user's own phrases. Each one does one or more of the fixed commands."""
    def __init__(self, path):
        self.path = path
        try:
            self.all = [{"say": str(p["say"]), "do": [str(d) for d in p["do"]]} for p in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, KeyError, TypeError):
            self.all = []

    def save(self, say, do):
        """Returns what is wrong, or None."""
        say, do = str(say).strip()[:100], [d.strip()[:300] for d in do if d.strip()][:10]
        if not plain(say):
            return "Skriv vad du ska säga."
        if not do:
            return "Skriv vad som ska hända."
        for line in do:
            if not parse(line):
                return f"Jag förstår inte ”{line}”. Skriv ett kommando per rad, till exempel: öppna Steam."
        rest = [p for p in self.all if plain(p["say"]) != plain(say)]
        if len(rest) >= MAX_PHRASES:
            return "Det finns redan för många fraser."
        self.write([*rest, {"say": say, "do": do}])

    def remove(self, say):
        self.write([p for p in self.all if p["say"] != say])

    def write(self, phrases):
        new = self.path.with_suffix(".ny")
        new.write_text(json.dumps(phrases, ensure_ascii=False, indent=2), encoding="utf-8")
        new.replace(self.path)
        self.all = phrases

    def match(self, texts):
        best = None
        for text in texts:
            for p in self.all:
                score = max(SequenceMatcher(None, plain(t), plain(p["say"])).ratio() for t in (text, clean(text)))
                if score >= CLOSE and (best is None or score > best[0]):
                    best = score, p
        return best and best[1]


class Voice:
    """Decides what the user meant. `texts` are the phone's guesses, the best one first."""
    def __init__(self, phrases, programs):
        self.phrases = phrases
        self.programs = {p["namn"]: p["oppna"] for p in programs}

    def target(self, name, apps, folders):
        """(name, what to open), or None."""
        known = {k: folders[v] for k, v in FOLDERS.items() if v in folders}
        choices = {}  # what the PC has comes before web pages with the same name
        for some in (self.programs, apps, known, PLACES):
            choices.update({k: t for k, t in some.items() if k not in choices})
        if found := find(name, choices):
            return found, choices[found]
        if re.fullmatch(r"(?:[a-z0-9åäö-]+\.)+[a-z]{2,10}", name.lower()):
            return name.lower(), "https://" + name.lower()
        return None

    def understand(self, texts, apps, folders):
        """(note, steps). No steps: the note says why."""
        missing = None
        own = self.phrases.match(texts)
        for lines in ([own["do"]] if own else []) + [[t] for t in texts]:
            notes, steps = [], []
            for line in lines:
                found = parse(line)
                if not found and find(clean(line), [n for n in (*self.programs, *apps) if plain(n) == plain(clean(line))]):
                    found = "", [{"t": "open", "name": clean(line)}]  # only the program's name
                if not found:
                    break
                note, todo = found
                for step in todo:
                    if step["t"] == "open":
                        target = self.target(step["name"], apps, folders)
                        if not target:
                            missing = missing or f"Hittar inget som heter ”{step['name']}” på datorn."
                            break
                        note, step = f"Öppnar {target[0]}", {"t": "open", "target": target[1]}
                    steps.append(step)
                else:
                    notes.append(note)
                    continue
                break
            if len(notes) == len(lines):
                return ", ".join(notes), steps
        return missing or f"Jag förstod inte ”{texts[0] if texts else ''}”.", []
