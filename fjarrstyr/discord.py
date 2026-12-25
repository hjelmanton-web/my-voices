"""Calls someone on Discord the way a person does it with the keyboard.

Discord has no other way to start a private call from outside. The name in the window's title is
checked before the call, so that nobody else is called by mistake.
"""
import time

from voice import plain

PROGRAMS = {"discord.exe", "discordptb.exe", "discordcanary.exe"}
START = 40  # seconds; Discord may have to start, and look for updates of its own first


class Problem(Exception):
    pass


def wait_for(check, seconds, pause=0.2):
    end = time.monotonic() + seconds
    while not (found := check()):
        if time.monotonic() > end:
            return None
        time.sleep(pause)
    return found


def call(pc, name, pause=1.0):
    def title():
        program, text = pc.front_window()
        return text if program.lower() in PROGRAMS else None

    def ready():
        text = title()
        if text is None:
            pc.focus(PROGRAMS)
        return text if text and "updater" not in text.lower() else None

    was_open = pc.focus(PROGRAMS)
    try:
        pc.launch("discord://-/channels/@me")
    except OSError:
        raise Problem("Discord verkar inte vara installerat på datorn.") from None
    if not wait_for(ready, START):
        raise Problem("Discord öppnades inte på datorn.")
    time.sleep(pause if was_open else pause * 6)  # a newly started Discord loads for a while

    def right_chat():
        return f" {plain(name)} " in f" {plain(title() or '')} "

    for attempt in range(2):
        if title() is None:
            break
        pc.press("esc")
        pc.press("k", ["ctrl"])
        time.sleep(pause * 0.6)
        pc.type_text("@" + name)  # @ looks for people only
        time.sleep(pause * 1.5)
        if title() is None:
            break
        pc.press("enter")
        if wait_for(right_chat, pause * 4):
            time.sleep(pause)
            if not right_chat():
                break
            pc.press("discordcall", ["ctrl"])
            return
    text = title()
    if text is None:
        raise Problem("Ett annat fönster kom framför Discord, så jag ringde inte. Försök igen.")
    pc.press("esc")  # closes the search
    raise Problem(f"Hittade inte chatten med ”{name}”, så jag ringde inte. Discord visar ”{text}”.")
