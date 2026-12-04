"""Stand-ins for Discord and the model, for testing the commands without either."""
from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

import discord

import bot as botmod
import cogs.roleplay as rpc
from conftest import default_settings
from rp import content
from services.llm import GenResult, Pace

BOT_ID, OWNER, MEMBER, STRANGER, LISTED = 100, 1, 20, 30, 40
REPLY = 'Wren: *She looks up from the lamp.* "You came by boat in this fog?"'


class _Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Log:
    """What both kinds of channel share: messages kept in a list, newest last."""

    def history(self, limit=30, before=None):
        async def newest_first():
            log = [message for message in self.log if before is None or message.id < before.id]
            for message in list(reversed(log))[:limit]:
                yield message

        return newest_first()

    async def send(self, text, **kw):
        message = SimpleNamespace(
            id=1000 + len(self.log), author=SimpleNamespace(id=BOT_ID, bot=True, display_name="Bot"),
            content=text, clean_content=text, webhook_id=None, mentions=[], reference=None, attachments=[],
            view=kw.get("view"), unreacted=[],
        )

        async def edit(content=None, **options):
            message.content = message.clean_content = content

        async def delete():
            self.log.remove(message)

        async def remove_reaction(emoji, who):
            message.unreacted.append((str(emoji), who.id))

        message.edit, message.delete, message.remove_reaction = edit, delete, remove_reaction
        self.log.append(message)
        self.sent.append(text)
        return message

    def typing(self):
        return _Typing()


class DM(discord.DMChannel, _Log):
    def __init__(self, channel_id):
        self.id, self.log, self.sent = channel_id, [], []

    history, send, typing = _Log.history, _Log.send, _Log.typing


class Channel(_Log):
    category = None

    def __init__(self, channel_id):
        self.id, self.log, self.sent = channel_id, [], []


class Model:
    """Answers every request with the same line, and keeps the prompts it was given."""

    name = "fake"

    def __init__(self, text=REPLY):
        self.text, self.prompts, self.params, self.pace = text, [], [], Pace()

    async def chat(self, messages, params):
        self.prompts.append(messages)
        self.params.append(params)
        return GenResult(self.text, 5.0, 800, 30, "stop", "fake", "fake-model")

    @property
    def system(self) -> str:
        return self.prompts[-1][0]["content"]

    @property
    def scene(self) -> list[str]:
        return [m["content"].split("\n\n[Next turn")[0] for m in self.prompts[-1][1:]]

    @property
    def next_turn(self) -> str:
        return self.prompts[-1][-1]["content"].split("[Next turn: ")[-1].split(".")[0]


def make_bot(docs, *, dm=True, allow_in=("age_restricted",), allowed_ids=(), members=(OWNER, MEMBER), rp_channel=True):
    settings = default_settings()
    settings.dm.enabled = dm
    settings.content.allow_restricted_in = list(allow_in)
    settings.rp.debounce_seconds = 0.01
    # Most of these tests look for a sheet in the system prompt, where the layout before 1.0 puts it.
    # The layout that places notes in the scene has its own tests, which ask for it.
    settings.rp.sheets = "prefix"
    asked = []

    async def fetch_member(user_id):
        asked.append(user_id)
        if user_id not in members:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")
        return object()

    guild = SimpleNamespace(get_member=lambda user_id: None, fetch_member=fetch_member)
    bot = SimpleNamespace(
        settings=settings, dev_id=OWNER, guild_id=7, user=SimpleNamespace(id=BOT_ID), llm=Model(),
        llm_lock=asyncio.Lock(), reply_priority=contextlib.nullcontext, dm_allowed_ids=set(allowed_ids),
        get_guild=lambda guild_id: guild, place_kinds=botmod.Bot.place_kinds, is_rp_channel=lambda channel: rp_channel,
        membership_checks=asked,
    )
    bot.world_of = lambda channel: botmod.Bot.world_of(SimpleNamespace(settings=settings, is_open_channel=lambda c: True), channel)
    bot.restricted_allowed = lambda channel, override="": content.allowed_here(
        bot.place_kinds(channel), list(settings.content.allow_restricted_in), override
    )
    return bot


def make_roleplay(docs, **options):
    """A Roleplay cog on stand-ins. Returns (cog, the model it will ask)."""
    bot = make_bot(docs, **options)
    cog = rpc.Roleplay.__new__(rpc.Roleplay)
    cog.bot, cog.cfg, cog.docs = bot, bot.settings, docs
    cog.logger = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, exception=lambda *a: (_ for _ in ()).throw(AssertionError(a)))
    cog._waiting, cog._since_bot, cog._trigger = {}, {}, {}
    cog._dm_checked, cog._dm_refused, cog._dm_greeted = {}, set(), set()
    cog._auto, cog._again_busy, cog._tries = {}, set(), {}
    docs.voice_of = lambda message_id: ""
    return cog, bot.llm


async def say(cog, channel, text, *, user=MEMBER, name="Dana"):
    """A person posts a message, and the bot does whatever it does about it. Returns reactions added."""
    reactions = []

    async def add_reaction(emoji):
        reactions.append(emoji)

    message = SimpleNamespace(
        id=1000 + len(channel.log), guild=None if isinstance(channel, DM) else SimpleNamespace(id=7), channel=channel,
        webhook_id=None, mentions=[], reference=None, attachments=[], content=text, clean_content=text,
        author=SimpleNamespace(id=user, bot=False, display_name=name), add_reaction=add_reaction,
    )
    channel.log.append(message)
    await cog.on_message(message)
    pending = cog._waiting.get(channel.id)
    if pending:
        await pending
    return reactions


class Interaction:
    """A slash command being run. Public answers are posted to the channel, like the real thing."""

    def __init__(self, channel, *, user=MEMBER, name="Dana", moderator=False):
        self.channel, self.channel_id = channel, getattr(channel, "id", 0)
        # A command run in a direct message has no server, and the person no roles there.
        private = isinstance(channel, DM)
        self.guild = None if private else SimpleNamespace(id=7)
        self.guild_id = None if private else 7
        self.type = discord.InteractionType.application_command
        self.user = SimpleNamespace(id=user, display_name=name)
        if not private:
            self.user.guild_permissions = SimpleNamespace(manage_messages=moderator)
        self.text, self.private, self.view, self.file, self.message, self.modal = None, None, None, None, None, None
        self.followups, self.edits = [], []
        outer = self

        class Response:
            async def send_message(self, text, ephemeral=False, view=None, file=None, **kw):
                outer.text, outer.private, outer.view, outer.file = text, ephemeral, view, file
                if not ephemeral and hasattr(channel, "send"):
                    outer.message = await channel.send(text)

            async def defer(self, **kw):
                pass

            async def edit_message(self, **kw):
                outer.edits.append(kw)

            async def send_modal(self, modal):
                outer.modal = modal

        class Followup:
            async def send(self, text, ephemeral=False, view=None, file=None, **kw):
                outer.followups.append(text)
                outer.text, outer.private, outer.view, outer.file = text, ephemeral, view, file

        self.response, self.followup = Response(), Followup()

    async def original_response(self):
        return self.message
