"""The bot's behaviour with Discord replaced by small fakes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from test_session import FakePipeline

from voice_origin.config import Settings
from voice_origin.discord_bot import bot as module
from voice_origin.discord_bot.bot import ConsentView, OriginBot
from voice_origin.session import SessionError, SessionManager

ALICE, BOB, MODERATOR = 1, 2, 3


def member(user_id=ALICE, channel=None, bot=False):
    voice = SimpleNamespace(channel=channel) if channel else None
    return SimpleNamespace(id=user_id, display_name=f"user{user_id}", mention=f"<@{user_id}>", bot=bot, voice=voice)


def interaction(user, moderator=False):
    i = MagicMock()
    i.user = user
    i.permissions.mute_members = moderator
    i.response = AsyncMock()
    i.response.is_done = MagicMock(return_value=False)
    i.followup = AsyncMock()
    return i


def channel():
    return SimpleNamespace(connect=AsyncMock(return_value=SimpleNamespace(disconnect=AsyncMock())))


@pytest.fixture
def receivers(monkeypatch):
    made = []

    class FakeReceiver:
        def __init__(self, voice, user_id, on_frame):
            self.user_id, self.on_frame, self.running, self.stats = user_id, on_frame, False, None
            made.append(self)

        def start(self): self.running = True
        def stop(self): self.running = False

    monkeypatch.setattr(module, "ParticipantReceiver", FakeReceiver)
    return made


def scenario(test):
    """Run `test(bot, sessions)` inside an event loop, which discord.py requires."""

    async def main():
        sessions = SessionManager(FakePipeline, 60)
        await test(OriginBot(Settings(), sessions), sessions)

    asyncio.run(main())


def command(bot, name):
    return bot.tree.get_command("origin").get_command(name).callback


def test_commands_are_registered():
    async def test(bot, _):
        names = {c.name for c in bot.tree.get_command("origin").commands}
        assert names == {"start", "invite", "pause", "resume", "result", "stop"}
        assert not bot.intents.members and not bot.intents.message_content

    scenario(test)


def test_inviting_someone_does_not_start_listening():
    async def test(bot, sessions):
        room = channel()
        i = interaction(member(BOB))
        await command(bot, "invite")(i, member(ALICE, room))
        text = i.response.send_message.call_args.args[0]
        assert "<@1>" in text and "never saved" in text and "60 minutes" in text
        assert sessions.current is None and not room.connect.called

    scenario(test)


def test_only_the_participant_can_press_the_buttons():
    async def test(bot, _):
        view = ConsentView(bot, member(ALICE))
        assert await view.interaction_check(interaction(member(ALICE))) is True
        assert await view.interaction_check(interaction(member(BOB), moderator=True)) is False

    scenario(test)


def test_agree_listen_and_leave(receivers):
    async def test(bot, sessions):
        room = channel()
        alice = member(ALICE, room)
        view = ConsentView(bot, alice)
        i = interaction(alice)
        await view.children[0].callback(i)
        assert receivers[0].running and receivers[0].user_id == ALICE
        assert room.connect.call_args.kwargs["self_deaf"] is False
        assert "with their consent" in i.followup.send.call_args.args[0]
        pipeline = sessions.current.pipeline

        elsewhere = SimpleNamespace(channel=channel())
        await bot.on_voice_state_update(member(BOB), alice.voice, elsewhere)
        await bot.on_voice_state_update(alice, alice.voice, SimpleNamespace(channel=room))  # only muted
        assert sessions.current
        await bot.on_voice_state_update(alice, alice.voice, elsewhere)
        assert sessions.current is None and not receivers[0].running and "stop" in pipeline.log
        room.connect.return_value.disconnect.assert_awaited()

    scenario(test)


def test_declining_does_nothing():
    async def test(bot, sessions):
        room = channel()
        await ConsentView(bot, member(ALICE, room)).children[1].callback(interaction(member(ALICE, room)))
        assert sessions.current is None and not room.connect.called

    scenario(test)


def test_failed_connection_cleans_up():
    async def test(bot, sessions):
        room = SimpleNamespace(connect=AsyncMock(side_effect=TimeoutError))
        i = interaction(member(ALICE, room))
        await bot.begin_session(i, member(ALICE, room))
        assert sessions.current is None and "timed out" in i.followup.send.call_args.args[0]

    scenario(test)


def test_leaving_while_the_bot_connects_wins(receivers):
    async def test(bot, sessions):
        room = channel()
        voice = room.connect.return_value

        async def slow_connect(**_):
            sessions.end()
            return voice

        room.connect = slow_connect
        await bot.begin_session(interaction(member(ALICE, room)), member(ALICE, room))
        assert not receivers[0].running and sessions.current is None
        voice.disconnect.assert_awaited()

    scenario(test)


def test_who_may_stop_and_see_results(receivers):
    async def test(bot, sessions):
        alice = member(ALICE, channel())
        await bot.begin_session(interaction(alice), alice)
        for name in ("stop", "result", "pause"):
            with pytest.raises(SessionError):
                await command(bot, name)(interaction(member(BOB)))
        with pytest.raises(SessionError):
            await command(bot, "result")(interaction(member(MODERATOR), moderator=True))
        await command(bot, "stop")(interaction(member(MODERATOR), moderator=True))
        assert sessions.current is None

    scenario(test)


def test_participant_must_be_in_a_voice_channel():
    async def test(bot, _):
        with pytest.raises(SessionError, match="voice channel"):
            await command(bot, "start")(interaction(member(ALICE)))

    scenario(test)
