"""The Discord bot: consent dialog, commands, and starting/stopping reception."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import tasks

from ..config import Settings
from ..session import SessionError, SessionManager
from .receiver import ListeningVoiceClient, ParticipantReceiver

log = logging.getLogger(__name__)

CONSENT_TEXT = (
    "**{name}, may this bot analyse how you speak?**\n"
    "If you agree, the bot joins your voice channel and guesses which country and region your "
    "accent, words and phrasing sound like.\n\n"
    "• It listens to **you only**. Other people's audio is discarded before it is decrypted.\n"
    "• Everything runs on the bot owner's computer. **Audio and transcripts are never saved**, "
    "and are not sent to any other service.\n"
    "• **The bot owner sees the live result** on a dashboard. You can see it with `/origin result`.\n"
    "• It is a guess about how you sound, not about your nationality or background, and it is often wrong.\n"
    "• Stop whenever you like with `/origin stop` or by leaving the channel. That erases the result too. "
    "It also stops by itself after {minutes} minutes.\n\n"
    "Saying no has no consequences."
)


class ConsentView(discord.ui.View):
    """Yes/no buttons that only the participant can press."""

    def __init__(self, bot: OriginBot, participant: discord.Member) -> None:
        super().__init__(timeout=300)
        self._bot = bot
        self._participant = participant

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self._participant.id:
            return True
        await interaction.response.send_message(
            f"Only {self._participant.display_name} can answer this.", ephemeral=True
        )
        return False

    @discord.ui.button(label="I agree, start listening to me", style=discord.ButtonStyle.success)
    async def agree(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Thanks. Connecting…", view=None)
        await self._bot.begin_session(interaction, self._participant)

    @discord.ui.button(label="No thanks", style=discord.ButtonStyle.secondary)
    async def decline(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="No problem. Nothing was analysed.", view=None)


class OriginBot(discord.Client):
    def __init__(self, settings: Settings, sessions: SessionManager) -> None:
        # No privileged intents: the bot needs neither message contents nor the member list.
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(intents=intents)
        self.settings = settings
        self.sessions = sessions
        self.tree = app_commands.CommandTree(self)
        self._voice: ListeningVoiceClient | None = None
        self._receiver: ParticipantReceiver | None = None
        self._add_commands()

    async def setup_hook(self) -> None:
        if self.settings.guild_id:
            guild = discord.Object(self.settings.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        self._tick.start()

    async def on_ready(self) -> None:
        log.info("Logged in as %s. Type /origin start in your server.", self.user)

    async def close(self) -> None:
        await self.end_session()
        await super().close()

    # --- Session control ------------------------------------------------------------------

    async def begin_session(self, interaction: discord.Interaction, participant: discord.Member) -> None:
        """Called only from the participant's own click on "I agree"."""
        try:
            channel = _voice_channel_of(participant)
            session = self.sessions.begin(
                consenting_user_id=interaction.user.id,
                participant_id=participant.id,
                name=participant.display_name,
            )
        except SessionError as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return

        try:
            # self_deaf must be off: Discord sends no audio to a deafened client.
            self._voice = await channel.connect(cls=ListeningVoiceClient, self_deaf=False, self_mute=True)
            receiver = ParticipantReceiver(self._voice, participant.id, session.on_frame)
            receiver.start()
        except Exception as error:
            log.exception("Could not start listening")
            await self.end_session()
            await interaction.followup.send(f"I could not start listening: {_explain(error)}", ephemeral=True)
            return
        if session.ended:  # the participant left or stopped while the bot was connecting
            receiver.stop()
            await self._disconnect()
            return
        self._receiver = receiver
        session.receive_stats = lambda: receiver.stats

        # Public, so that everyone in the call knows a listening bot is present and why.
        await interaction.followup.send(
            f"🎙️ Listening to **{discord.utils.escape_markdown(participant.display_name)}** only, with their "
            f"consent. Nobody else's voice is processed. `/origin stop` ends it.",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def end_session(self) -> bool:
        """Stop listening and erase the results. Safe to call at any time."""
        ended = self.sessions.end() is not None
        if self._receiver:
            self._receiver.stop()
            self._receiver = None
        await self._disconnect()
        return ended

    async def _disconnect(self) -> None:
        voice, self._voice = self._voice, None
        if voice:
            await voice.disconnect(force=True)

    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        session = self.sessions.current
        if session is None or before.channel == after.channel:
            return
        participant_left = member.id == session.user_id
        bot_removed = self.user is not None and member.id == self.user.id and before.channel is not None
        if participant_left or bot_removed:
            log.info("The participant or the bot left the channel; ending the session")
            await self.end_session()

    @tasks.loop(seconds=1)
    async def _tick(self) -> None:
        if self.sessions.tick():
            log.info("Time limit reached; ending the session")
            await self.end_session()

    # --- Commands -------------------------------------------------------------------------

    def _add_commands(self) -> None:
        group = app_commands.Group(name="origin", description="Accent analysis, opt-in only", guild_only=True)

        @group.command(name="start", description="Have your own accent analysed")
        async def start(interaction: discord.Interaction) -> None:
            await self._ask(interaction, interaction.user, ephemeral=True)

        @group.command(name="invite", description="Ask someone whether their accent may be analysed")
        @app_commands.describe(member="They must agree themselves before anything happens")
        async def invite(interaction: discord.Interaction, member: discord.Member) -> None:
            await self._ask(interaction, member, ephemeral=member.id == interaction.user.id)

        @group.command(name="pause", description="Stop listening for a while, keep the result so far")
        async def pause(interaction: discord.Interaction) -> None:
            self.sessions.pause(interaction.user.id)
            await interaction.response.send_message("Paused. `/origin resume` continues.", ephemeral=True)

        @group.command(name="resume", description="Continue after a pause")
        async def resume(interaction: discord.Interaction) -> None:
            self.sessions.resume(interaction.user.id)
            await interaction.response.send_message("Listening again.", ephemeral=True)

        @group.command(name="result", description="See your own result so far")
        async def result(interaction: discord.Interaction) -> None:
            session = self.sessions.current
            if session is None or session.user_id != interaction.user.id:
                raise SessionError("You have no session running.")
            estimate = session.pipeline.estimate
            text = estimate.to_text() if estimate else "Nothing yet. Keep talking for half a minute or so."
            await interaction.response.send_message(text[:2000], ephemeral=True)

        @group.command(name="stop", description="Stop listening and erase the result")
        async def stop(interaction: discord.Interaction) -> None:
            session = self.sessions.current
            if session is None:
                raise SessionError("No session is running.")
            # Stopping is always the safe direction, so moderators may do it too.
            if session.user_id != interaction.user.id and not interaction.permissions.mute_members:
                raise SessionError("Only the participant or a moderator can stop the session.")
            await interaction.response.defer(ephemeral=True)
            await self.end_session()
            await interaction.followup.send("Stopped. The result has been erased.", ephemeral=True)

        @self.tree.error
        async def on_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
            cause = getattr(error, "original", error)
            if not isinstance(cause, SessionError):
                log.error("Command failed", exc_info=cause)
            message = str(cause) if isinstance(cause, SessionError) else "Something went wrong. See the bot's log."
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)

        self.tree.add_command(group)

    async def _ask(self, interaction: discord.Interaction, participant: discord.Member, *, ephemeral: bool) -> None:
        if participant.bot:
            raise SessionError("Bots have no accent to analyse.")
        if self.sessions.current:
            raise SessionError("A session is already running.")
        _voice_channel_of(participant)  # fail early, with a helpful message
        text = CONSENT_TEXT.format(name=participant.mention, minutes=self.settings.max_session_minutes)
        await interaction.response.send_message(
            text,
            view=ConsentView(self, participant),
            ephemeral=ephemeral,
            allowed_mentions=discord.AllowedMentions(users=[participant]),
        )


def _voice_channel_of(member: discord.Member) -> discord.VoiceChannel | discord.StageChannel:
    if member.voice is None or member.voice.channel is None:
        raise SessionError(f"{member.display_name} needs to be in a voice channel first.")
    return member.voice.channel


def _explain(error: Exception) -> str:
    if isinstance(error, discord.opus.OpusNotLoaded):
        return "the Opus library is missing on the bot's computer (see README, “Install”)."
    if isinstance(error, TimeoutError):
        return "connecting to the voice channel timed out. Does the bot have the Connect permission?"
    return "see the bot's log for details."
