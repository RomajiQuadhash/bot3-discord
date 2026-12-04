"""Roleplay in the configured channels, voicing characters from the docs folder.

The bot is not told who to play. For each message it reads the recent scene,
decides whether it is being spoken to and which character should answer (see
rp.cast), and replies in that character's voice.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from dataclasses import dataclass, replace
from types import SimpleNamespace

import discord
from discord import Interaction, app_commands
from discord.ext import commands

import access
import sharing
from rp import content, ooc
from rp.cast import NARRATOR, Casting, decide, mention_position, names_kind, same_character, same_name
from rp.docs import ChannelSettings, DocsStore, alias_key, is_person
from rp.length import AUTO, MODES, SHORTER, plan_length, trim_to_sentence
from rp.prompt import (
    FREEFORM,
    LOOSE,
    STYLES,
    SceneMessage,
    brief_sheet,
    build_messages,
    build_system_prompt,
    one_turn,
    split_speaker,
    stop_sequences,
)
from rp.stream import (
    CAST_IN_STREAM, IN_PREFIX, IN_STREAM, UNUSABLE, Entry, SceneStream, Summaries, fits, note_for, place,
    summarise, summary_key, summary_source, window,
)
from services.llm import GenParams
from settings import resolve_path

LENGTH_CHOICES = [app_commands.Choice(name=m, value=m) for m in MODES]
RESPOND_CHOICES = [
    app_commands.Choice(name="conversational: when addressed, and to keep a chat going", value="conversational"),
    app_commands.Choice(name="addressed: only when mentioned, replied to or named", value="addressed"),
    app_commands.Choice(name="always: to every message", value="always"),
    app_commands.Choice(name="off: stay silent here", value="off"),
]
CONTENT_CHOICES = [
    app_commands.Choice(name="lift: restricted notes may be used here", value=content.OPEN),
    app_commands.Choice(name="enforce: never use restricted notes here", value=content.FILTERED),
    app_commands.Choice(name="default: follow the server's setting for this kind of channel", value=content.DEFAULT),
]
DISCORD_LIMIT = 2000
DM_INTRO = (
    "-# This is a private roleplay with me. Name a character to talk to them, or just start the "
    "scene. Nothing said here is added to my notes or kept in my log of replies. A message that "
    "starts with (( or // is out of character, and I leave it alone."
)
# The typed commands a direct message understands, in place of slash commands.
DM_COMMANDS = ("help", "start", "world", "pin", "unpin", "reserve", "release", "length", "style", "status")
STYLE_CHOICES = [
    app_commands.Choice(name="strict: keep to the notes", value="strict"),
    app_commands.Choice(name="loose: notes are background, the scene comes first", value="loose"),
    app_commands.Choice(name="freeform: names and setting only, improvise the rest", value="freeform"),
    app_commands.Choice(name="default: follow the server's setting", value=""),
]
# Out-of-character directions handed to the model: how many, and how long each.
MAX_DIRECTIONS, DIRECTION_CHARS = 4, 300
# How many characters can be kept for the players in one scene.
MAX_RESERVED = 12
MAX_OPENING = 1500
# How a switch between roleplay and out-of-character talk is acknowledged in a
# channel: a reaction on the message that made it, which adds no noise.
MODE_REACTIONS = {"rp": "\N{PERFORMING ARTS}", "ooc": "\N{SPEECH BALLOON}"}
MODE_LINES = {
    "rp": "Back in character, in a new scene.",
    "ooc": "Out of character: I will stay quiet until a message begins with {marker} again.",
}
DM_REFUSAL = (
    "-# I am not set up to roleplay with you in direct messages. That is decided by the owner of "
    "the server I belong to."
)
# What the output file holds in place of a reply written in a direct message.
DM_NOT_RECORDED = "(a reply in a direct message; its text is not recorded)"
_NAME_HEADER = re.compile(r"\A\*\*(.{1,60}?)\*\*\n")
# A reaction with either of these on the bot's latest reply asks for another try at it.
AGAIN = ("\N{ANTICLOCKWISE DOWNWARDS AND UPWARDS OPEN CIRCLE ARROWS}", "\N{CLOCKWISE DOWNWARDS AND UPWARDS OPEN CIRCLE ARROWS}")
OPENING_NOTE = (
    "## This turn\nThe message below is not part of the story. It is a player's setup for a new scene, said "
    "out of character. Write the opening post of that scene: where and when it is, who is there and what is "
    "happening. Stop at a moment that invites the player's character to act. Do not write what the player's "
    "own character says, does or thinks, and do not answer or mention the setup itself."
)
PLAYER_NOTE = (
    "## This turn\nIn this scene you are writing the other side: the part a player would write. Write the next "
    "post as the player's character{who}, in answer to what has just happened: what they do and say next. Write "
    "only for that character{others}. Move the scene forward, and do not end it."
)
# Seconds after a reply before a slow model is asked for a summary it owes.
SUMMARY_WAIT = 5
MAX_FEEDBACK = 1500


@dataclass
class Draft:
    """A reply as written, before it is posted."""

    speaker: str
    text: str
    result: object
    casting: Casting
    plan: object
    player: bool = False  # written as the player's side of a scene the bot writes both sides of


class FeedbackForm(discord.ui.Modal):
    """A box for what a person thought of the writing, as a scene is concluded."""

    def __init__(self, cog: "Roleplay") -> None:
        super().__init__(title="Conclude this scene")
        self.cog = cog
        self.feedback = discord.ui.TextInput(
            label="How was the writing?",
            style=discord.TextStyle.paragraph,
            placeholder="Style, pace, voice, length, what worked and what did not. Leave empty to just end the scene.",
            max_length=MAX_FEEDBACK,
            required=False,
        )
        self.add_item(self.feedback)

    async def on_submit(self, i: Interaction) -> None:
        await self.cog.conclude(i, self.feedback.value or "")


class AutoplayForm(discord.ui.Modal):
    """A box for the starter of an autoplay scene, which can run to several lines."""

    def __init__(self, cog: "Roleplay", count: int, capped: str, player: str, scene_here: bool) -> None:
        super().__init__(title=f"Autoplay: {count} posts"[:45])
        self.cog, self.count, self.capped = cog, count, capped
        self.starter = discord.ui.TextInput(
            label="The player's opening post",
            style=discord.TextStyle.paragraph,
            placeholder=("Leave both empty to carry on the scene already here." if scene_here
                         else "Written as the player would write it. My side answers it."),
            max_length=MAX_OPENING,
            # Either this or a setup will do, and a box cannot say "one of these two".
            required=False,
        )
        self.setup = discord.ui.TextInput(
            label="Or a setup, and I write the opening",
            style=discord.TextStyle.paragraph,
            placeholder="Who is there, where, what is going on, and who the player is.",
            max_length=MAX_OPENING,
            required=False,
        )
        self.player = discord.ui.TextInput(
            label="The player's character (optional)",
            default=player.strip()[:80] or None,
            placeholder="Only if the opening does not make it plain.",
            max_length=80,
            required=False,
        )
        self.add_item(self.starter)
        self.add_item(self.setup)
        self.add_item(self.player)

    async def on_submit(self, i: Interaction) -> None:
        channel = await self.cog._dm_channel(i)
        await self.cog._begin_autoplay(
            i, channel, self.count, self.capped, self.starter.value or "", self.player.value or "", self.setup.value or "")


class AutoplayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"autoplay\|(?P<what>more|end)\|(?P<count>\d+)"):
    """A button under the notice that ends an autoplay run: more posts, or an end with feedback.

    It keeps nothing in memory. What it does and how many posts it stands
    for are carried in the button's own ID, and the scene is found from
    where it was pressed. So it still works after the bot has been
    restarted, where a button tied to a running program would fail with
    Discord's "this interaction failed".
    """

    def __init__(self, what: str, count: int, cog: "Roleplay | None" = None) -> None:
        self.what, self.count, self.cog = what, count, cog
        label = f"Continue: {count} more" if what == "more" else "Conclude with feedback"
        style = discord.ButtonStyle.primary if what == "more" else discord.ButtonStyle.secondary
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"autoplay|{what}|{count}"))

    @classmethod
    async def from_custom_id(cls, interaction: Interaction, item: discord.ui.Button, match, /):
        cog = next((c for c in interaction.client.cogs.values() if hasattr(c, "_start_autoplay")), None)
        return cls(match["what"], int(match["count"]), cog)

    async def callback(self, i: Interaction) -> None:
        cog = self.cog
        if cog is None or not access.in_dm(i) or not cog._may_autoplay(i.user.id):
            await i.response.send_message("-# That button is not yours to press here.", ephemeral=True)
            return
        if self.what == "end":
            # Closing the box without sending it leaves the scene as it is.
            await i.response.send_modal(FeedbackForm(cog))
            return
        channel = await cog._dm_channel(i)
        most = int(getattr(cog.cfg.rp, "autoplay_max_messages", 20))
        # Take the buttons away first, so the run cannot be started twice.
        await i.response.edit_message(view=None)
        cog._start_autoplay(channel, max(1, min(self.count, most)))


class AutoplayView(discord.ui.View):
    """What to do when the posts asked for have been written: more of them, or an end."""

    def __init__(self, cog: "Roleplay", count: int) -> None:
        super().__init__(timeout=None)
        self.add_item(AutoplayButton("more", count, cog))
        self.add_item(AutoplayButton("end", count, cog))


class Roleplay(commands.GroupCog, name="rp"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.settings
        self.docs = DocsStore(resolve_path(self.cfg.paths.docs_dir))
        self.logger = logging.getLogger(__name__)
        self._waiting: dict[int, asyncio.Task] = {}
        # Messages seen in a channel since the bot last spoke there.
        self._since_bot: dict[int, int] = {}
        # How the pending reply in a channel was triggered: (mentioned, replied-to character).
        self._trigger: dict[int, tuple[bool, str]] = {}
        # Direct messages: who has been checked against the server's members
        # (and when), who has been told no, and which chats have been greeted.
        self._dm_checked: dict[int, tuple[bool, float]] = {}
        self._dm_refused: set[int] = set()
        self._dm_greeted: set[int] = set()
        # Direct messages where the bot is writing a scene alone, and channels
        # where a reply is being written again.
        self._auto: dict[int, asyncio.Task] = {}
        self._again_busy: set[int] = set()
        # For each reply written again: how many times, and when last.
        self._tries: dict[int, tuple[int, float]] = {}

    # --- deciding whether to look closer -------------------------------------
    def _in_scope(self, channel: discord.abc.Messageable) -> bool:
        return self.bot.is_rp_channel(channel)

    def _replied_character(self, message: discord.Message) -> str:
        """The character behind the bot message this message replies to, if any."""
        ref = message.reference.resolved if message.reference else None
        if isinstance(ref, discord.Message) and ref.author.id == self.bot.user.id:
            return self._voice_and_text(ref)[0]
        return ""

    def _playable(self) -> list[str]:
        """The characters on file, without sheets that carry a person's name.

        Notes taken from roleplay can end up filed under the name of someone
        who writes there. A person on the server is not a character for the
        bot to play, unless the owner lists the name as both.
        """
        people = self.docs.people()
        shared = getattr(self.cfg.rp, "shared_names", [])
        # A species is not a character either: it is what some characters are.
        kinds = {alias_key(kind) for kind in self.docs.species()}
        return [
            name for name in self.docs.character_names()
            if alias_key(name) not in kinds and not is_person(name, people, shared)
        ]

    def _kinds_in_scene(self, history, cast: dict[str, str], style: str, open_here: bool) -> dict[str, str]:
        """Notes on the species this scene involves: named in it lately, or on the sheets of its cast."""
        rp = self.cfg.rp
        names, most = self.docs.species_names(), getattr(rp, "max_species", 2)
        if not names or style == FREEFORM or most <= 0:
            return {}
        recent = " ".join(m.text for m in history[-6:])
        # A species may go by more than one name; any of them brings its notes.
        called: dict[str, list[str]] = {}
        for name, kind in self.docs.kind_names().items():
            called.setdefault(kind, []).append(name)
        found = [n for n in names if any(names_kind(c, recent) for c in called.get(n, [n]))]
        # On a cast member's sheet, or in their very name: "Marsh Hound Moss" is a marsh hound.
        about = [*cast.values(), *cast.keys()]
        found += [n for n in names if any(names_kind(c, text) for c in called.get(n, [n]) for text in about)]
        chars = getattr(rp, "species_chars", 600)
        notes: dict[str, str] = {}
        for name in dict.fromkeys(found):
            full = content.visible(self.docs.species_sheet(name), open_here)
            text = brief_sheet(full, chars) if style == LOOSE else full[:chars]
            if text.strip():
                notes[name] = text
            if len(notes) >= most:
                break
        return notes

    def _style(self, settings: ChannelSettings) -> str:
        chosen = settings.style or getattr(self.cfg.rp, "style", "strict")
        return chosen if chosen in STYLES else "strict"

    def _bot_names(self) -> list[str]:
        user = self.bot.user
        return [n for n in (getattr(user, "display_name", ""), getattr(user, "name", "")) if n]

    def _worth_a_look(self, message: discord.Message, respond: str, pinned: str) -> bool:
        """A cheap first filter; rp.cast.decide makes the real call on the full scene."""
        if respond == "off":
            return False
        if respond == "always" or self.bot.user in message.mentions:
            return True
        if self._replied_character(message):
            return True
        names = self._playable() + list(self.docs.other_names()) + ([pinned] if pinned else [])
        if any(mention_position(name, message.content) >= 0 for name in names):
            return True
        if any(names_kind(kind, message.content) for kind in self.docs.kind_names()):
            return True
        since = self._since_bot.get(message.channel.id)
        # Unknown after a restart: let the scene itself decide.
        return respond == "conversational" and (
            since is None or since < self.cfg.rp.sticky_messages
        )

    # --- direct messages -------------------------------------------------------
    def _settings_for(self, channel) -> ChannelSettings:
        """A channel's saved settings. In a direct message every line is meant for the bot."""
        settings = self.docs.channel(channel.id)
        return replace(settings, respond="always") if isinstance(channel, discord.DMChannel) else settings

    async def _dm_partner_ok(self, user) -> bool:
        """May this person roleplay with the bot in direct messages?"""
        if not self.cfg.dm.enabled:
            return False
        if self.bot.dm_allowed_ids:
            return user.id in self.bot.dm_allowed_ids
        if user.id == self.bot.dev_id:
            return True
        # Otherwise: anyone who is in the server. Asked of Discord at most
        # every ten minutes per person.
        known = self._dm_checked.get(user.id)
        if known and time.time() - known[1] < 600:
            return known[0]
        guild = self.bot.get_guild(self.bot.guild_id)
        member = False
        if guild is not None:
            member = guild.get_member(user.id) is not None
            if not member:
                try:
                    await guild.fetch_member(user.id)
                    member = True
                except discord.HTTPException:
                    member = False
        self._dm_checked[user.id] = (member, time.time())
        return member

    def _dm_command(self, text: str) -> tuple[str, str] | None:
        """A typed command in a direct message as (name, the rest), or None for ordinary text.

        Only the known command names count, so a line of roleplay that happens
        to start with the prefix is still roleplay.
        """
        prefix = self.cfg.dm.command_prefix
        if not prefix or not text.startswith(prefix):
            return None
        word, _, rest = text[len(prefix):].strip().partition(" ")
        return (word.lower(), rest.strip()) if word.lower() in DM_COMMANDS else None

    def _run_dm_command(self, channel, name: str, arg: str) -> str:
        """Carry out a typed command and say what was done."""
        prefix = self.cfg.dm.command_prefix
        settings = self.docs.channel(channel.id)
        worlds = self.docs.world_names()
        if name == "start":
            return "New scene. I will answer your opening." if arg else "New scene. Your next message opens it."
        if name == "help":
            marker = self.cfg.rp.scene_break
            return (
                f"Commands here: `{prefix}start <opening>` begins a new scene and I answer the opening "
                f"(`{prefix}start` alone, and your next message opens it); `{prefix}world <name>` sets the world this scene is in (`{prefix}world none` "
                f"clears it, `{prefix}world` lists them); `{prefix}pin <character>` makes me speak as one "
                f"character and `{prefix}unpin` lets me choose again; `{prefix}reserve <character>` keeps a "
                f"character for you, so I never play them in this scene, and `{prefix}release` gives them back; "
                f"`{prefix}length auto, brief, short, medium "
                f"or long`; `{prefix}style strict, loose or freeform` sets how closely I keep to my notes; "
                f"`{prefix}status` shows the current setup."
                + (f" A message that starts with `{marker}` begins a new scene." if marker else "")
                + (
                    f" One that starts with `{self.cfg.rp.rp_toggle}` pauses the roleplay for out-of-character talk, "
                    "and the next one resumes it in a new scene."
                    if self.cfg.rp.rp_toggle
                    else ""
                )
            )
        if name == "world":
            if not arg:
                here = f"This scene is set in **{settings.world}**." if settings.world else "This scene is not set in any world."
                known = f" Worlds: {', '.join(worlds)}." if worlds else " No worlds are on file."
                return here + known
            if arg.lower() in ("none", "clear", "off"):
                settings.world = ""
                self.docs.save_channel(channel.id, settings)
                return "This scene is no longer set in any world."
            exact = [w for w in worlds if w.lower() == arg.lower()]
            close = exact or [w for w in worlds if w.lower().startswith(arg.lower())]
            if len(close) != 1:
                return f"I do not have a world called \"{arg[:60]}\". Worlds: {', '.join(worlds) or 'none on file'}."
            settings.world = close[0]
            self.docs.save_channel(channel.id, settings)
            return f"This scene is now set in **{close[0]}**."
        if name == "pin":
            if not arg:
                return f"Say who: `{prefix}pin <character>`."
            names = self.docs.character_names()
            loose = [n for n in names if same_character(n, arg)]
            known = next((n for n in names if same_name(n, arg)), None) or (loose[0] if len(loose) == 1 else None)
            settings.character = known or arg[:80]
            self.docs.save_channel(channel.id, settings)
            return f"Pinned to **{settings.character}** here." + ("" if known else " No sheet on file, so I will improvise.")
        if name == "unpin":
            settings.character = ""
            self.docs.save_channel(channel.id, settings)
            return "No pinned character. I will work out who should speak."
        if name == "reserve":
            return self._reserve(channel.id, arg, f"`{prefix}release`") if arg else f"Say who: `{prefix}reserve <character>`."
        if name == "release":
            return self._release(channel.id, arg)
        if name == "style":
            if arg.lower() not in (*STYLES, "default"):
                return f"Choose one of: {', '.join(STYLES)}, default. Now: {self._style(settings)}."
            settings.style = "" if arg.lower() == "default" else arg.lower()
            self.docs.save_channel(channel.id, settings)
            return f"Play style set to **{self._style(settings)}**."
        if name == "length":
            if arg.lower() not in MODES:
                return f"Choose one of: {', '.join(MODES)}."
            settings.length = arg.lower()
            self.docs.save_channel(channel.id, settings)
            return f"Reply length set to **{settings.length}**."
        # status
        who = f"pinned to **{settings.character}**" if settings.character else "speaker chosen from the scene"
        where = f"set in **{settings.world}**" if settings.world else "no world set"
        level = content.explain(self.bot.place_kinds(channel), list(self.cfg.content.allow_restricted_in), settings.content)
        mode = "out of character (paused)" if settings.mode == "ooc" else "in character"
        return (
            f"Length: {settings.length} | style: {self._style(settings)} | {who} | {where} | {mode} | {level}"
            + self._reserved_line(settings)
        )

    # --- characters kept for the players ---------------------------------------------
    def _known_character(self, text: str) -> str:
        """The sheet a typed name means, or '' when no one sheet fits."""
        names = self._playable()
        exact = next((n for n in names if same_name(n, text)), "")
        other = next((sheet for old, sheet in self.docs.other_names().items() if same_name(old, text) and sheet in names), "")
        loose = [n for n in names if same_character(n, text)]
        return exact or other or (loose[0] if len(loose) == 1 else "")

    def _reserve(self, channel_id: int, who: str, release: str) -> str:
        """Keep a character for the players in this scene, and say what was done."""
        who = " ".join(who.split())[:80]
        name = self._known_character(who) or who
        settings = self.docs.channel(channel_id)
        if any(same_name(name, kept) for kept in settings.reserved):
            return f"**{name}** is already kept for the players in this scene."
        if len(settings.reserved) >= MAX_RESERVED:
            return f"{MAX_RESERVED} characters are already kept for the players here. Release one first with {release}."
        settings.reserved.append(name)
        self.docs.save_channel(channel_id, settings)
        pinned = " The pin on them is set aside meanwhile." if settings.character and same_name(settings.character, name) else ""
        return f"I will not play **{name}** in this scene.{pinned} {release} gives them back, and so does a new scene."

    def _release(self, channel_id: int, who: str) -> str:
        settings = self.docs.channel(channel_id)
        who = " ".join(who.split())[:80]
        if not settings.reserved:
            return "No character is kept for the players in this scene."
        if not who:
            settings.reserved = []
            self.docs.save_channel(channel_id, settings)
            return "No character is kept for the players now. I may play anyone the scene calls for."
        name = self._known_character(who) or who
        gone = [kept for kept in settings.reserved if same_name(kept, name)] or [
            kept for kept in settings.reserved if same_character(kept, who)
        ]
        if len(gone) != 1:
            return f"**{who}** is not one of them. Kept for the players here: {', '.join(settings.reserved)}."
        settings.reserved.remove(gone[0])
        self.docs.save_channel(channel_id, settings)
        return f"I may play **{gone[0]}** again."

    @staticmethod
    def _reserved_line(settings: ChannelSettings) -> str:
        return f" | never played by me in this scene: {', '.join(settings.reserved)}" if settings.reserved else ""

    async def _heed(self, message: discord.Message) -> None:
        """Act on an out-of-character line that says who may play whom.

        Answered in small print, so the people in the scene can see what was
        understood and put it right if it was wrong.
        """
        text = message.content or ""
        if not getattr(self.cfg.rp, "read_ooc", True) or ooc.after(text, self.cfg.rp.rp_toggle) is not None:
            return
        line = ooc.unwrap(text)
        # A cheap look first: most out-of-character talk is not about this.
        if not re.search(r"play|control|voic|puppet|mine|dibs|hands off|yours|\bban|\bbot\b|\bto me\b|\bby me\b|\btak|\bhandl", line, re.I):
            return
        channel = message.channel
        private = isinstance(channel, discord.DMChannel)
        settings = self.docs.channel(channel.id)
        found = ooc.directives(
            line, [*self._playable(), *settings.reserved], self.docs.other_names(),
            addressed=private or self.bot.user in getattr(message, "mentions", []), bot_names=self._bot_names(),
        )
        release = f"`{self.cfg.dm.command_prefix}release`" if private else "`/rp release`"
        said = [
            self._reserve(channel.id, name, release) if kind == ooc.RESERVE else self._release(channel.id, name)
            for kind, name in found.changes[:4]
        ]
        if found.unclear:
            said = [f"I could not tell which character you mean. {release.replace('release', 'reserve')} with their name does it."]
        if said:
            await channel.send(f"-# {' '.join(said)}"[:1900], allowed_mentions=discord.AllowedMentions.none())

    def _scene_break_releases(self, message: discord.Message) -> None:
        """A scene break ends the scene, and with it the claims made for that scene."""
        if ooc.after(message.content or "", self.cfg.rp.scene_break) is None:
            return
        settings = self.docs.channel(message.channel.id)
        if settings.reserved or settings.scene_setup:
            settings.reserved, settings.scene_setup = [], ""
            self.docs.save_channel(message.channel.id, settings)

    # --- starting a scene ---------------------------------------------------------
    def _begin_scene(self, channel, by: str, opening: str, after: int) -> None:
        """Start a new scene after a given message, and answer its opening if it has one.

        Nothing said before that message belongs to the new scene. The channel
        is put back in character. With an opening, the bot answers it at once,
        choosing who speaks from what it says. Without one, the next message
        from a person opens the scene and is answered whatever it says.
        """
        opening = opening.strip()[:MAX_OPENING]
        settings = self.docs.channel(channel.id)
        settings.mode = "rp"
        settings.scene_after, settings.scene_opening, settings.scene_by = after, opening, by
        settings.scene_open = not opening
        settings.reserved = []  # claims on characters last for one scene
        settings.scene_setup, settings.scene_auto = "", False
        self.docs.save_channel(channel.id, settings)
        self._stop_autoplay(channel.id)
        self._since_bot.pop(channel.id, None)
        if opening:
            # An opening is addressed to the bot by its nature.
            self._trigger[channel.id] = (True, "")
            waiting = self._waiting.pop(channel.id, None)
            if waiting and not waiting.done():
                waiting.cancel()
            self._waiting[channel.id] = asyncio.create_task(self._reply_soon(channel))

    # --- in and out of character ------------------------------------------------
    async def _switch_mode(self, message: discord.Message) -> tuple[bool, bool]:
        """Handle the toggle marker and say whether this message should go on to get a reply.

        Returns (carry on, the channel is in character). A message that begins
        with the marker switches the channel between roleplay and
        out-of-character talk. Text after a marker that resumes the roleplay
        is the first line of it. While a channel is out of character, nothing
        there gets a reply.
        """
        channel = message.channel
        settings = self.docs.channel(channel.id)
        rest = ooc.after(message.content or "", self.cfg.rp.rp_toggle)
        if rest is None:
            return settings.mode != "ooc", settings.mode != "ooc"
        settings.mode = "rp" if settings.mode == "ooc" else "ooc"
        if settings.mode == "ooc":
            # The scene ends here. Claims made during the pause are for the
            # scene that follows it, so the list is emptied now, not on return.
            settings.reserved, settings.scene_setup = [], ""
        self.docs.save_channel(channel.id, settings)
        if isinstance(channel, discord.DMChannel):
            line = MODE_LINES[settings.mode].format(marker=self.cfg.rp.rp_toggle)
            await channel.send(f"-# {line}")
        else:
            try:
                await message.add_reaction(MODE_REACTIONS[settings.mode])
            except discord.HTTPException:
                pass  # no permission to react: the switch still happened
        return settings.mode == "rp" and bool(rest), settings.mode == "rp"

    async def _on_direct_message(self, message: discord.Message) -> None:
        channel = message.channel
        if not isinstance(channel, discord.DMChannel) or message.author.bot or not self.cfg.dm.enabled:
            return
        if not await self._dm_partner_ok(message.author):
            if message.author.id not in self._dm_refused:
                self._dm_refused.add(message.author.id)
                await channel.send(DM_REFUSAL)
            return
        command = self._dm_command(message.content or "")
        if command:
            # Answered in small print, which keeps it out of the scene.
            sent = await channel.send(
                f"-# {self._run_dm_command(channel, *command)}"[:1900], allowed_mentions=discord.AllowedMentions.none()
            )
            if command[0] == "start":
                self._begin_scene(channel, message.author.display_name, command[1], sent.id)
            return
        if not message.content:
            return
        carry_on, _ = await self._switch_mode(message)
        # Out-of-character asides get no reply, as in a channel.
        if not carry_on or ooc.explicit(message.content):
            await self._heed(message)
            return
        self._scene_break_releases(message)
        if channel.id not in self._dm_greeted:
            self._dm_greeted.add(channel.id)
            # Say how this works the first time, and only then.
            spoken_before = False
            async for earlier in channel.history(limit=30):
                if earlier.author.id == self.bot.user.id:
                    spoken_before = True
                    break
            if not spoken_before:
                prefix = self.cfg.dm.command_prefix
                await channel.send(DM_INTRO + (f" `{prefix}help` lists a few commands." if prefix else ""))
        settings = self.docs.channel(channel.id)
        # A person who writes in a scene the bot was writing alone has joined it.
        self._stop_autoplay(channel.id)
        if settings.scene_open or settings.scene_auto:
            # This is the first line of a scene started without an opening.
            settings.scene_open = settings.scene_auto = False
            self.docs.save_channel(channel.id, settings)
        waiting = self._waiting.pop(channel.id, None)
        if waiting and not waiting.done():
            waiting.cancel()
        self._waiting[channel.id] = asyncio.create_task(self._reply_soon(channel))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.id == self.bot.user.id:
            return
        if message.guild is None:
            await self._on_direct_message(message)
            return
        if message.guild.id != self.bot.guild_id:
            return
        # Character-proxy tools post through webhooks; other bots are ignored.
        if message.author.bot and message.webhook_id is None:
            return
        if not self._in_scope(message.channel):
            return
        carry_on, _ = await self._switch_mode(message)
        if not carry_on or ooc.explicit(message.content or ""):
            await self._heed(message)
            return
        self._scene_break_releases(message)
        channel_id = message.channel.id
        settings = self.docs.channel(channel_id)
        # The first message after a scene was started without an opening is
        # the opening: it is answered whether or not it names anyone.
        opens_scene = settings.scene_open
        if opens_scene:
            settings.scene_open = False
            self.docs.save_channel(channel_id, settings)
        look = opens_scene or self._worth_a_look(message, settings.respond, settings.character)
        if channel_id in self._since_bot:
            self._since_bot[channel_id] += 1
        if not look:
            return

        mentioned, replied = self._trigger.get(channel_id, (False, ""))
        self._trigger[channel_id] = (
            mentioned or opens_scene or self.bot.user in message.mentions,
            self._replied_character(message) or replied,
        )
        # Debounce: proxy tools delete and repost messages, and players often
        # send a burst. Wait briefly, then answer the scene as it stands.
        # Only a reply that is still waiting is replaced; one already being
        # generated finishes, and the newer message gets its own reply after.
        waiting = self._waiting.pop(channel_id, None)
        if waiting and not waiting.done():
            waiting.cancel()
        self._waiting[channel_id] = asyncio.create_task(self._reply_soon(message.channel))

    async def _reply_soon(self, channel: discord.abc.Messageable) -> None:
        await asyncio.sleep(self.cfg.rp.debounce_seconds)
        self._waiting.pop(channel.id, None)
        try:
            await self._reply(channel)
        except Exception:
            self.logger.exception("Failed to generate a reply")

    # --- reading the scene ---------------------------------------------------
    def _voice_and_text(self, msg: discord.Message) -> tuple[str, str]:
        """Which character one of the bot's own messages was, and its text."""
        text = msg.clean_content
        header = _NAME_HEADER.match(text)
        if header:
            text = text[header.end():]
        voice = self.docs.voice_of(msg.id) or (header.group(1) if header else "") or NARRATOR
        return voice, text

    async def _scene_history(
        self, channel: discord.abc.Messageable, before: int = 0
    ) -> tuple[list[SceneMessage], bool, list[str]]:
        """The scene as the model should see it, whether the latest message is out of character, and directions.

        With `before`, the scene as it stood just before that message.

        Directions are out-of-character lines about the bot, from this scene
        or from the pause just before it: "bot, keep her quiet and wary".
        They are not part of the scene, and are given to the model apart
        from it.

        Read newest first, so reading can stop at the message that began the
        scene: a scene break, or the marker that brought the channel back
        into character. Left out of the scene: the bot's own notices, typed
        commands, and messages that mark themselves as out of character.
        """
        rp = self.cfg.rp
        private = isinstance(channel, discord.DMChannel)
        # The channel's mode now. Walking back, each toggle marker means the
        # messages before it were in the other mode.
        settings = self.docs.channel(channel.id)
        mode = settings.mode
        latest_ooc: bool | None = None  # set by the newest message from a person
        history: list[SceneMessage] = []
        from_the_start = False  # read back as far as a scene begun with the start command
        directions: list[str] = []
        before_scene = False  # past the scene's first message, in the pause that came before it
        bot_names = self._bot_names()

        def direction(msg, text: str) -> None:
            if not getattr(rp, "read_ooc", True) or len(directions) >= MAX_DIRECTIONS:
                return
            line = ooc.unwrap(text)
            if line and (private or self.bot.user in getattr(msg, "mentions", []) or ooc.mentions_bot(line, bot_names)):
                directions.append(f"{msg.author.display_name}: {line[:DIRECTION_CHARS]}")

        # With the notes placed in the scene, old messages are let go a block
        # at a time (rp.stream.window), so more than the scene's usual length
        # is read back here.
        limit = rp.history_messages + (2 * rp.stream_block if self._notes_in_scene() else 0)
        reading = (
            channel.history(limit=limit, before=discord.Object(id=before))
            if before else channel.history(limit=limit)
        )
        async for msg in reading:
            if settings.scene_after and msg.id <= settings.scene_after:
                from_the_start = not before_scene
                break
            if not msg.content:
                continue
            if before_scene:
                # Only what was said to the bot during the pause is of use now.
                if msg.author.bot or (private and self._dm_command(msg.content)):
                    continue
                if ooc.after(msg.clean_content, rp.rp_toggle) is not None:
                    break  # the marker that began the pause
                direction(msg, msg.clean_content)
                continue
            if msg.author.id == self.bot.user.id:
                # The bot's own small-print notices are not part of the scene.
                if msg.content.startswith("-# ") or mode == "ooc":
                    continue
                voice, text = self._voice_and_text(msg)
                # Consecutive chunks of one long reply read as a single turn.
                # A post written as the player's side of an autoplay scene is the player's.
                history.append(SceneMessage(voice, text, not self.docs.was_played(msg.id), msg.id))
                continue
            if msg.author.bot and msg.webhook_id is None:
                continue
            if private and self._dm_command(msg.content):
                continue  # a typed command is not part of the scene
            text = msg.clean_content
            switched = ooc.after(text, rp.rp_toggle)
            if switched is not None:
                # This message made a switch, into the mode of everything newer.
                if latest_ooc is None:
                    latest_ooc = mode == "ooc" or not switched
                if mode == "rp":
                    # Coming back into character starts a new scene. Whatever
                    # follows the marker opens it, and nothing from before
                    # the break belongs to it.
                    if switched:
                        history.append(SceneMessage(msg.author.display_name, switched, False, msg.id))
                    before_scene = True
                    continue
                mode = "rp"  # older than a pause: the roleplay that was paused
                continue
            if mode == "ooc" or ooc.explicit(text):
                if latest_ooc is None:
                    latest_ooc = True
                direction(msg, text)
                continue
            opening = ooc.after(text, rp.scene_break)
            if opening is not None:
                # A scene break: whatever follows the marker opens the new scene.
                if latest_ooc is None:
                    latest_ooc = not opening
                if opening:
                    history.append(SceneMessage(msg.author.display_name, opening, False, msg.id))
                break
            history.append(SceneMessage(msg.author.display_name, text, False, msg.id))
            if latest_ooc is None:
                latest_ooc = False

        if from_the_start and settings.scene_opening and mode == "rp":
            # The opening the scene was started with is its first line.
            history.append(SceneMessage(settings.scene_by or "Narrator", settings.scene_opening, False))
            if latest_ooc is None:
                latest_ooc = False
        history.reverse()
        directions.reverse()
        return history, bool(latest_ooc), directions

    # --- generating ----------------------------------------------------------
    async def _reply(self, channel: discord.abc.Messageable) -> bool:
        """Answer the scene as it stands. False if there was nothing to say."""
        history, out_of_character, directions = await self._scene_history(channel)
        mentioned, replied_to = self._trigger.pop(channel.id, (False, ""))
        if out_of_character:
            # The latest message is not part of the roleplay, so there is
            # nothing to answer, however the earlier scene stands.
            self.logger.info("Staying quiet: out of character")
            return False
        draft = await self._write(channel, history, directions, mentioned, replied_to)
        if draft is None:
            return False
        await self._post(channel, draft)
        return True

    def _players_side(self, casting: Casting, history: list[SceneMessage], settings: ChannelSettings) -> Casting:
        """The casting for a post written as the player, in a scene the bot writes both sides of.

        The player's characters are the ones the starter was written from
        the view of, any named as the player's when the scene began, and
        whoever the player's side has already posted as. The characters the
        bot's own side has voiced are, for this one post, not to be written.
        """
        theirs = list(dict.fromkeys([
            *settings.reserved, *(casting.written or {}),
            *(m.author for m in history if not m.is_bot and m.author not in (settings.scene_by, NARRATOR)),
        ]))
        mine = list(dict.fromkeys(m.author for m in history if m.is_bot and m.author != NARRATOR))
        theirs = [name for name in theirs if not any(same_name(name, voiced) for voiced in mine)]
        return Casting(True, theirs[0] if theirs else "", theirs[: self.cfg.rp.max_cast], mine, "the player's side", {})

    async def _write(
        self, channel, history: list[SceneMessage], directions: list[str], mentioned: bool, replied_to: str,
        opening: bool = False,
    ) -> Draft | None:
        """Write the next post of a scene, without posting it. None when there is nothing to say.

        `opening`: the one message in `history` is a player's setup, and the
        post to write is the opening of the scene it describes.
        """
        settings = self._settings_for(channel)
        private = isinstance(channel, discord.DMChannel)
        rp = self.cfg.rp
        # In a scene the bot writes both sides of, the sides take turns: after
        # a post of its own comes one written as the player.
        as_player = private and settings.scene_auto and not opening and bool(history) and history[-1].is_bot
        if settings.scene_setup and not opening:
            directions = [
                f"The setup this scene was begun from, given by {settings.scene_by or 'a player'}: {settings.scene_setup}",
                *directions,
            ]
        async with contextlib.AsyncExitStack() as held:
            # Names the owner merged into a sheet still reach that character.
            also = self.docs.other_names()
            casting = decide(
                history,
                self._playable(),
                respond="always" if opening else settings.respond,
                pinned=settings.character,
                mentioned=mentioned or opening,
                replied_to=replied_to,
                sticky_messages=rp.sticky_messages,
                max_cast=rp.max_cast,
                also=also,
                reserved=settings.reserved,
                kinds=list(self.docs.kind_names()),
            )
            # Sync the cheap counter with what the scene actually shows.
            bot_turns = [n for n, m in enumerate(history) if m.is_bot]
            self._since_bot[channel.id] = len(history) - 1 - bot_turns[-1] if bot_turns else 99
            if not casting.reply and not as_player:
                self.logger.info(f"Staying quiet: {casting.reason}")
                return None
            if as_player:
                casting = self._players_side(casting, history, settings)
                # From the player's chair, the bot's posts are the other person's.
                history = [SceneMessage(m.author, m.text, not m.is_bot, m.id) for m in history]
            named_theirs = private and settings.scene_auto and bool(settings.reserved) and not as_player
            if (opening or named_theirs) and casting.written:
                # A setup says what characters are doing without playing them:
                # "Wren finds a stranger at the door" does not make Wren the
                # person's. Only a character they claimed is theirs. The same
                # holds for an autoplay starter whose player's character was named.
                back = [name for name in casting.written if not any(same_name(name, kept) for kept in settings.reserved)]
                casting = replace(
                    casting, cast=list(dict.fromkeys([*casting.cast, *back]))[: rp.max_cast],
                    players=[name for name in casting.players if name not in back], written={},
                )
                if opening and back and casting.reason == "named in the message":
                    # A setup speaks to nobody. The first name in it may be a
                    # place or a passer-by; a character it tells of is the
                    # better one to open with.
                    casting = replace(
                        casting, lead=back[0], reason="told of in the setup",
                        cast=list(dict.fromkeys([back[0], *casting.cast]))[: rp.max_cast],
                    )
            # Before anyone has been played, who speaks is a guess from the
            # names in one post, and a name in it may turn out to be the other
            # person's character. The room for notes is then shared out
            # equally, not spent on the first name.
            guessed = opening or (not bot_turns and casting.reason == "named in the message")

            # Only now is the model needed. Announce the reply first, so that
            # background note-taking gives up the model, then wait for it.
            held.enter_context(self.bot.reply_priority())
            await held.enter_async_context(self.bot.llm_lock)

            # The likely speaker gets a full sheet; the rest of the cast, a short one.
            # Notes marked restricted are used only where the server allows
            # them; elsewhere they are left out before anything is cut to size.
            open_here = self.bot.restricted_allowed(channel, settings.content)
            style = self._style(settings)

            def sheet(name: str, lead: bool) -> str:
                """What the model is given about a character, by the channel's play style."""
                if style == FREEFORM:
                    return ""
                full = content.visible(self.docs.character_sheet(name), open_here)
                most, least = (
                    (rp.loose_sheet_chars, rp.loose_other_chars) if style == LOOSE else (rp.sheet_chars, rp.other_sheet_chars)
                )
                limit = most if lead else least
                if guessed and len(casting.cast) > 1 and name in casting.cast:
                    limit = (most + least * (len(casting.cast) - 1)) // len(casting.cast)
                return brief_sheet(full, limit) if style == LOOSE else full[:limit]

            world_chars = {FREEFORM: 0, LOOSE: rp.loose_world_chars}.get(style, rp.world_chars)
            # Where the notes are placed in the scene, the system prompt holds
            # no sheet, and is the same whoever speaks.
            in_scene = self._notes_in_scene() and style != FREEFORM
            stream = None
            if in_scene:
                history, stream = await self._scene_with_notes(channel, history, casting, also, open_here, style)
            cast = {} if in_scene else {name: sheet(name, i == 0) for i, name in enumerate(casting.cast)}
            # A channel's world is its channel group. A direct message has
            # none, unless the person set one for the scene.
            scene_world = self.bot.world_of(channel) or (
                settings.world if private and settings.world in self.docs.world_names() else ""
            )
            system = build_system_prompt(
                cast,
                casting.players,
                self.docs.premise(),
                content.visible(self.docs.world(), open_here)[:world_chars],
                scene_world,
                content.visible(self.docs.world_notes(scene_world), open_here)[:world_chars],
                self.docs.world_names(),
                {name: [old for old, sheet in also.items() if sheet == name] for name in cast},
                general_audience=not open_here and self.cfg.content.general_audience_elsewhere,
                # Characters a person is writing: their notes, briefly, so the
                # scene's other characters can react to who they are.
                style=style,
                directions=directions,
                writers=casting.written,
                kinds=self._kinds_in_scene(history, cast, style, open_here),
                played={
                    name: sheet(name, False)
                    for name in [
                        n for n in dict.fromkeys(
                            casting.players if as_player else [*settings.reserved, *(casting.written or {})])
                        if self.docs.character_sheet(n)
                    ][:2]
                },
                cast_note=CAST_IN_STREAM if in_scene else "",
            )
            if opening:
                system += "\n\n" + OPENING_NOTE
            elif as_player:
                system += "\n\n" + PLAYER_NOTE.format(
                    who=f", {casting.lead}" if casting.lead else "",
                    others=f", never for {', '.join(casting.players)}" if casting.players else "",
                )
            partner_texts = [m.text for m in history if not m.is_bot]
            # An opening sets a scene: "auto" would match it to the length of the setup.
            length = settings.length
            if opening and length in (AUTO, SHORTER):
                length = "medium" if length == AUTO else "short"
            # Plan once to see the prompt, ask how much can be written in the
            # time left after reading it, then plan again within that budget.
            ctx_size = self.cfg.llama.ctx_size
            voices = casting.cast if in_scene else None
            if stream is not None:
                # Too long for the model: let go of a block of old messages, as
                # the scene's own growth would, and never one message at a time.
                first_plan = plan_length(length, partner_texts)
                while len(history) > rp.stream_block and not fits(
                    system, place(history, stream.entries), first_plan.max_tokens, ctx_size
                ):
                    history = history[rp.stream_block:]
                    stream.start = next((m.id for m in history if m.id), 0)
                    self._let_go(stream, history, casting)
                self.docs.save_scene_stream(channel.id, stream.dump())
                history = place(history, stream.entries)
            draft = build_messages(
                system, history, plan_length(length, partner_texts), casting.lead, ctx_size, voices
            )
            budget = self.bot.llm.pace.budget_tokens(draft, self.cfg.llm.max_seconds)
            if budget is not None:
                # When reading a fresh prompt eats the whole budget, a late
                # reply of usable size beats a late fragment.
                budget = max(budget, rp.min_reply_tokens)
            plan = plan_length(length, partner_texts, budget)
            messages = build_messages(system, history, plan, casting.lead, ctx_size, voices)
            sampling = self.cfg.sampling
            stops = stop_sequences(casting.players, casting.cast, casting.lead)
            async with channel.typing():
                result = await self.bot.llm.chat(
                    messages,
                    GenParams(
                        max_tokens=plan.max_tokens,
                        temperature=sampling.temperature,
                        top_p=sampling.top_p,
                        min_p=sampling.min_p,
                        repeat_penalty=sampling.repeat_penalty,
                        stop=stops,
                    ),
                )

        # Enforce the stops here too, in case a backend ignored them.
        raw = result.text
        for stop in stops:
            raw = raw.split(stop, 1)[0]
        speaker, text = split_speaker(raw, casting.cast, casting.lead)
        if result.truncated:
            text = trim_to_sentence(text)
        if not text:
            self.logger.warning("Model returned an empty reply")
            return None
        text = one_turn(text)
        if any(same_name(speaker, name) for name in casting.players) or is_person(
            speaker, self.docs.people(), getattr(rp, "shared_names", [])
        ):
            # Told not to, and it did anyway. Saying nothing is better than
            # speaking for a person, or for a character a player has claimed.
            self.logger.warning("Dropped a reply written as a player or a player's character")
            return None
        return Draft(speaker, text, result, casting, plan, as_player)

    # --- notes placed in the scene (rp.stream) -------------------------------------
    def _notes_in_scene(self) -> bool:
        return getattr(self.cfg.rp, "sheets", IN_PREFIX) == IN_STREAM

    @staticmethod
    def _let_go(stream: SceneStream, history: list[SceneMessage], casting: Casting) -> None:
        """After the scene has been cut back: drop the notes on characters who went with what was cut.

        Notes on someone still in the cast stay, at the top of what is left.
        """
        here = {m.id for m in history if m.id}
        stream.entries = [e for e in stream.entries if e.before in here or e.name in casting.cast]

    async def _scene_with_notes(
        self, channel, history: list[SceneMessage], casting: Casting, also: dict, open_here: bool, style: str
    ) -> tuple[list[SceneMessage], SceneStream]:
        """The messages to give the model, and what has been placed among them, with this reply's cast added.

        A character new to the scene gets their notes in front of the latest
        message. Everyone else's stay exactly where and as they were.
        """
        rp = self.cfg.rp
        stream = SceneStream.load(self.docs.scene_stream(channel.id))
        kept, start = window(history, stream.start, rp.history_messages, rp.stream_block)
        if start != stream.start:
            stream.start = start
            self._let_go(stream, kept, casting)
        latest = next((m.id for m in reversed(kept) if m.id), 0)
        for name in casting.cast:
            if not stream.has(name):
                notes = await self._short_notes(name, open_here, style)
                others = [old for old, sheet in also.items() if sheet == name]
                stream.entries.append(Entry(name, latest, note_for(name, notes, others)))
        spare = [e for e in stream.entries if e.name not in casting.cast]
        for entry in spare[: max(len(stream.entries) - rp.stream_max_sheets, 0)]:
            stream.entries.remove(entry)
        return kept, stream

    async def _short_notes(self, name: str, open_here: bool, style: str) -> str:
        """What is placed in the scene about a character: a summary of their sheet, or the sheet cut to size.

        A summary is made once and kept until the sheet changes. A fast
        model makes it on the spot. A slow one is not made to: the scene gets
        the cut sheet now, and the summary is made once the reply is out, for
        the next scene this character is in. Between scenes the note-taking
        side makes the ones still owed (Collation.summarise_sheets), so this
        is only met for a sheet that changed since.
        """
        rp = self.cfg.rp
        full = content.visible(self.docs.character_sheet(name), open_here)
        if not full.strip():
            return ""

        def cut_to(limit: int) -> str:
            return brief_sheet(full, limit) if style == LOOSE else full[:limit]

        source, words = summary_source(full, style, rp.sheet_chars), rp.stream_summary_words
        if not words or len(source) <= rp.stream_sheet_chars:
            return cut_to(rp.stream_sheet_chars)
        key, kept = summary_key(name, source, words), Summaries(self.docs.root)
        summary = kept.get(key)
        if summary:
            return cut_to(rp.stream_sheet_chars) if summary == UNUSABLE else summary
        speed = getattr(getattr(self.bot.llm, "pace", None), "write_tps", None)
        fast = speed >= rp.stream_summary_inline_tps if speed else self.cfg.llm.backend != "local"
        if not fast:
            self._summarise_later(name, source, words, key)
            return cut_to(rp.stream_sheet_chars)
        try:
            summary = await summarise(self.bot.llm, name, source, words)
        except Exception:
            self.logger.warning("Could not summarise a sheet; the cut sheet is used")
            return cut_to(rp.stream_sheet_chars)
        kept.put(key, summary or UNUSABLE)
        return summary or cut_to(rp.stream_sheet_chars)

    def _summarise_later(self, name: str, source: str, words: int, key: str) -> None:
        due = self.__dict__.setdefault("_summaries_due", {})
        if key in due:
            return

        async def work() -> None:
            try:
                await asyncio.sleep(SUMMARY_WAIT)
                idle = getattr(self.bot, "replies_idle", None)
                if idle is not None:
                    await idle.wait()
                async with self.bot.llm_lock:
                    summary = await summarise(self.bot.llm, name, source, words)
                Summaries(self.docs.root).put(key, summary or UNUSABLE)
            except Exception:
                self.logger.warning("Could not summarise a sheet in the background; it is tried again another time")
            finally:
                due.pop(key, None)

        due[key] = asyncio.create_task(work())

    def _chunks(self, speaker: str, text: str) -> list[str]:
        """A reply as the messages it is posted in: Discord takes only so much in one."""
        header = f"**{speaker}**\n" if self.cfg.rp.name_tag else ""
        room = DISCORD_LIMIT - len(header)
        return [header + text[start : start + room] for start in range(0, len(text), room)]

    async def _post(self, channel, draft: Draft) -> None:
        for chunk in self._chunks(draft.speaker, draft.text):
            sent = await channel.send(chunk, allowed_mentions=discord.AllowedMentions.none())
            self.docs.record_voice(sent.id, draft.speaker)
            if draft.player:
                self.docs.record_played(sent.id)
        self._since_bot[channel.id] = 0
        self._record(draft, isinstance(channel, discord.DMChannel), " | the player's side" if draft.player else "")

    def _record(self, draft: Draft, private: bool, note: str = "") -> None:
        """Keep a reply in the output file, with how it was made."""
        speaker, text, result, casting, plan = draft.speaker, draft.text, draft.result, draft.casting, draft.plan
        if result.seconds > self.cfg.llm.max_seconds:
            self.logger.warning(
                f"Reply took {result.seconds:.0f}s, over the {self.cfg.llm.max_seconds}s budget"
            )
        speed = f"{result.tokens_per_second:.1f} tok/s" if result.tokens_per_second else "n/a"
        # The output file is there for the owner to review the bot's writing. A
        # direct message is someone's private scene, so only the fact of the
        # reply and its timings are kept.
        self.docs.append_output(
            speaker,
            DM_NOT_RECORDED if private else text,
            f"{result.model} | cast: {casting.reason} | {plan.mode} | {result.seconds:.1f}s | "
            f"{speed} | {result.prompt_tokens}+{result.completion_tokens} tok"
            + (" | direct message" if private else "") + note,
        )

    # --- another try at a reply ---------------------------------------------------
    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload) -> None:
        """A reaction with one of the two circling arrows on the bot's latest reply writes it again."""
        if payload.user_id == self.bot.user.id or str(payload.emoji) not in AGAIN:
            return
        if not getattr(self.cfg.rp, "regenerate", True):
            return
        try:
            if payload.guild_id is None:
                if not await self._dm_partner_ok(SimpleNamespace(id=payload.user_id)):
                    return
            elif payload.guild_id != self.bot.guild_id or getattr(payload.member, "bot", False):
                return
            channel = self.bot.get_channel(payload.channel_id) or await self.bot.fetch_channel(payload.channel_id)
            if payload.guild_id is not None and not self._in_scope(channel):
                return
            await self._again(channel, payload.message_id, payload.user_id, payload.emoji)
        except discord.HTTPException as exc:
            self.logger.warning(f"Could not write a reply again: {exc}")
        except Exception:
            self.logger.exception("Failed to write a reply again")

    async def _latest_reply(self, channel) -> list:
        """The messages of the bot's latest reply, oldest first; empty if a person has spoken since.

        A long reply is posted as several messages. One that fills a message
        and is followed by another in the same voice is part of the same reply.
        """
        tail = []
        async for msg in channel.history(limit=15):
            if msg.author.id != self.bot.user.id:
                break
            if not (msg.content or "").startswith("-# "):  # a notice is not a reply
                tail.append(msg)
        if not tail:
            return []
        reply, voice = [tail[0]], self._voice_and_text(tail[0])[0]
        for older in tail[1:]:
            if len(older.content) < DISCORD_LIMIT - 5 or self._voice_and_text(older)[0] != voice:
                break
            reply.append(older)
        return reply[::-1]

    async def _again(self, channel, message_id: int, user_id: int = 0, emoji=None) -> bool:
        """Write the bot's latest reply again, in place of what it said. False if that message is not it.

        Only the latest reply can be written again: an earlier one has been
        answered, and the scene has moved on from it.
        """
        if channel.id in self._again_busy or channel.id in self._auto:
            return False
        reply = await self._latest_reply(channel)
        marked = next((msg for msg in reply if msg.id == message_id), None)
        if marked is None:
            return False
        self._again_busy.add(channel.id)
        try:
            voice = self._voice_and_text(reply[0])[0]
            replaced = "".join(self._voice_and_text(msg)[1] for msg in reply)
            posted = getattr(reply[0], "created_at", None)
            history, _, directions = await self._scene_history(channel, before=reply[0].id)
            # The same character answers, as far as the scene allows.
            draft = await self._write(channel, history, directions, True, "" if voice == NARRATOR else voice)
            if draft is None:
                return False
            chunks = self._chunks(draft.speaker, draft.text)
            await reply[0].edit(content=chunks[0], allowed_mentions=discord.AllowedMentions.none())
            self.docs.record_voice(reply[0].id, draft.speaker)
            for extra in reply[1:]:
                with contextlib.suppress(discord.HTTPException):
                    await extra.delete()
            for chunk in chunks[1:]:
                sent = await channel.send(chunk, allowed_mentions=discord.AllowedMentions.none())
                self.docs.record_voice(sent.id, draft.speaker)
                if draft.player:
                    self.docs.record_played(sent.id)
            self._record(
                draft, isinstance(channel, discord.DMChannel), " | another try" + (" | the player's side" if draft.player else ""))
            try:
                self._note_again(channel, user_id, reply[0].id, voice, replaced, posted.timestamp() if posted else 0.0, draft, history)
            except Exception:
                self.logger.exception("Could not record a reply that was written again")
            # Taken off again so that the same reaction asks again. Not possible in a direct message.
            with contextlib.suppress(discord.HTTPException, AttributeError):
                await marked.remove_reaction(emoji, discord.Object(id=user_id))
            return True
        finally:
            self._again_busy.discard(channel.id)

    def _note_again(
        self, channel, user_id: int, message_id: int, voice: str, replaced: str, posted: float, draft: Draft,
        history: list[SceneMessage],
    ) -> None:
        """Keep a record of a reply that was written again, for a later look at why replies get redone.

        With it: the three messages before, what differs between the two
        tries, and whether the notes on anyone in the scene changed around
        then, which points at the notes and not the writing. A direct
        message is someone's private scene: unless it is the owner's own,
        only the fact and the figures are kept, not a word of it.
        """
        if not getattr(self.cfg.rp, "record_regenerated", True):
            return
        private = isinstance(channel, discord.DMChannel)
        words_kept = not private or user_id == self.bot.dev_id
        tries, last = self._tries.get(message_id, (0, 0.0))
        since = max(posted, last)  # when the try being replaced was written
        self._tries[message_id] = (tries + 1, time.time())
        if len(self._tries) > 500:
            self._tries.pop(next(iter(self._tries)))
        settings = self.docs.channel(channel.id)

        def words(text: str) -> set[str]:
            return set(re.findall(r"[\w']+", text.lower()))

        was, now = words(replaced), words(draft.text)
        changes = [
            "the same speaker" if same_name(voice, draft.speaker) else f"the speaker changed from {voice} to {draft.speaker}",
            f"{len(replaced.split())} words before, {len(draft.text.split())} after",
            f"{round(100 * len(now - was) / max(1, len(now)))}% of the words in the new one were not in the old",
        ]
        notes = []
        for name in dict.fromkeys([voice, draft.speaker, *draft.casting.cast]):
            path = self.docs.sheet_path(name)
            if name == NARRATOR or not path.exists():
                continue
            changed = path.stat().st_mtime
            if since and changed > since:
                notes.append(f"The notes on {name} changed after the replaced try was written and before this one. "
                             "This may have been a notes issue, not a writing one.")
            elif since and since - changed < 24 * 3600:
                notes.append(f"The notes on {name} changed in the day before the replaced try was written. "
                             "This could be a notes issue.")
        where = ("a direct message (the owner's)" if words_kept else "a direct message") if private else f"#{getattr(channel, 'name', channel.id)}"
        lines = [
            f"## {time.strftime('%Y-%m-%d %H:%M:%S')} | {draft.speaker} | try {tries + 1} at this reply | {where}",
            f"- Model: {draft.result.model} | style: {self._style(settings)} | length: {settings.length}"
            + (" | autoplay" + (", the player's side" if draft.player else "") if settings.scene_auto else ""),
            "- Changes: " + "; ".join(changes) + ".",
            *(f"- Notes: {line}" for line in notes),
        ]
        if words_kept:
            before = history[-3:]
            lines += [
                "", "### Before it", *(f"**{m.author}{' (the bot)' if m.is_bot else ''}:** {m.text}" for m in before),
                *([] if before else ["(nothing: it opened the scene)"]),
                "", "### Replaced", replaced, "", "### Written instead", draft.text,
            ]
        else:
            lines += ["", "(The words are not recorded: this was someone's private scene.)"]
        self.docs.append_regenerated("\n".join(lines))

    # --- a scene the bot opens ---------------------------------------------------
    async def _open_scene(self, channel, by: str, setup: str) -> None:
        """Write and post the opening of the scene a setup describes."""
        try:
            draft = await self._write(channel, [SceneMessage(by, setup, False)], [], True, "", opening=True)
            if draft is None:
                await channel.send("-# I could not write an opening for that. `/rp start` begins a scene with your own.")
                return
            await self._post(channel, draft)
        except Exception:
            self.logger.exception("Failed to write the opening of a scene")

    # --- ending a scene ----------------------------------------------------------
    def _end_scene(self, channel, after: int) -> None:
        """Nothing said up to this message belongs to whatever comes next."""
        self._stop_autoplay(channel.id)
        waiting = self._waiting.pop(channel.id, None)
        if waiting and not waiting.done():
            waiting.cancel()
        settings = self.docs.channel(channel.id)
        settings.scene_after, settings.scene_opening, settings.scene_by = after, "", ""
        settings.scene_open = settings.scene_auto = False
        settings.scene_setup, settings.reserved = "", []
        self.docs.save_channel(channel.id, settings)
        self._since_bot.pop(channel.id, None)
        self._trigger.pop(channel.id, None)

    async def conclude(self, i: Interaction, feedback: str) -> None:
        """End the scene here, and keep what the person said of the writing for the owner."""
        private = access.in_dm(i)
        channel = await self._dm_channel(i) if private else i.channel
        if not private and not self._in_scope(channel):
            await i.response.send_message("-# This channel is not set up for roleplay.", ephemeral=True)
            return
        feedback = feedback.strip()[:MAX_FEEDBACK]
        settings = self.docs.channel(channel.id)
        history = (await self._scene_history(channel))[0]
        mine = [m for m in history if m.is_bot]
        notice = f"-# Scene concluded by {i.user.display_name}." + (
            " Your feedback is kept for the owner." if feedback else ""
        ) + " What was said before this is no longer part of the scene."
        await i.response.send_message(notice, allowed_mentions=discord.AllowedMentions.none())
        sent = await i.original_response()
        if feedback:
            self.docs.append_feedback(
                " | ".join(filter(None, [
                    str(getattr(self.bot.llm, "model", "") or getattr(self.bot.llm, "name", "")),
                    f"style: {self._style(settings)}", f"length: {settings.length}",
                    f"{len(mine)} posts of mine, {len(history) - len(mine)} from people",
                    "voices: " + ", ".join(dict.fromkeys(m.author for m in mine)) if mine else "",
                    "autoplay" if settings.scene_auto else "",
                    "direct message" if private else "",
                    f"from {i.user.id}",
                ])),
                feedback,
            )
        self._end_scene(channel, getattr(sent, "id", 0) or settings.scene_after)

    # --- a scene the bot writes both sides of ------------------------------------
    async def cog_load(self) -> None:
        # So that the buttons under an autoplay notice work after a restart.
        self.bot.add_dynamic_items(AutoplayButton)

    def _may_autoplay(self, user_id: int) -> bool:
        who = getattr(self.cfg.rp, "autoplay", "owner")
        return who == "everyone" or (who == "owner" and user_id == self.bot.dev_id)

    def _stop_autoplay(self, channel_id: int) -> None:
        running = self._auto.pop(channel_id, None)
        if running and not running.done() and running is not asyncio.current_task():
            running.cancel()

    def _start_autoplay(self, channel, count: int, open_from: tuple[str, str] | None = None) -> None:
        self._stop_autoplay(channel.id)
        settings = self.docs.channel(channel.id)
        if not settings.scene_auto:
            settings.scene_auto = True
            self.docs.save_channel(channel.id, settings)
        self._auto[channel.id] = asyncio.create_task(self._autoplay(channel, count, open_from))

    async def _autoplay(self, channel, count: int, open_from: tuple[str, str] | None = None) -> None:
        """Write `count` posts of the scene one after another, its own side and the player's in turn, then ask what next.

        `open_from` is (who gave it, a setup): the first post is then the
        opening the bot writes from that setup, as /rp propose would, and
        the player's side answers it.
        """
        done = failed = 0
        try:
            if open_from:
                draft = await self._write(channel, [SceneMessage(open_from[0], open_from[1], False)], [], True, "", opening=True)
                if draft is None:
                    failed = 2  # with no opening there is no scene to go on with
                else:
                    await self._post(channel, draft)
                    done = 1
            while done < count and failed < 2:
                self._trigger[channel.id] = (True, "")
                if await self._reply(channel):
                    done, failed = done + 1, 0
                else:
                    failed += 1
        except asyncio.CancelledError:
            raise  # a person stepped in, or the scene was ended
        except Exception:
            self.logger.exception("Autoplay stopped on an error")
        if self._auto.get(channel.id) is asyncio.current_task():
            self._auto.pop(channel.id, None)
        short = "" if done == count else " I could not write the rest; the log has the reason."
        await channel.send(
            f"-# Autoplay: wrote {done} of {count} posts.{short} Continue, conclude with feedback, or send a "
            "message of your own to step into the scene. A circling-arrows reaction on the last post writes it again.",
            view=AutoplayView(self, count),
        )

    # --- commands ------------------------------------------------------------
    def _may_configure(self, i: Interaction) -> bool:
        # A direct message is the person's own scene, so its setup is theirs.
        # In the server it takes a moderator.
        return access.in_dm(i) or access.is_moderator(self.bot, i)

    async def _dm_channel(self, i: Interaction):
        """The direct-message channel a command was run in."""
        channel = i.channel
        return channel if isinstance(channel, discord.DMChannel) else await i.user.create_dm()

    async def _world_autocomplete(self, i: Interaction, current: str):
        names = [n for n in [*self.docs.world_names(), "none"] if current.lower() in n.lower()]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]

    @app_commands.command(description="In a direct message: set the world this scene is in.")
    @app_commands.describe(name="A world, or none to clear it. Leave empty to see which worlds there are.")
    @app_commands.autocomplete(name=_world_autocomplete)
    async def world(self, i: Interaction, name: str = "") -> None:
        if not access.in_dm(i):
            await i.response.send_message(
                "-# On the server, a scene's world is the channel group it is in. `/rp world` is for direct messages.",
                ephemeral=True)
            return
        channel = await self._dm_channel(i)
        await i.response.send_message(
            f"-# {self._run_dm_command(channel, 'world', ' '.join(name.split()))}"[:1900],
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _denied(self, i: Interaction) -> bool:
        if self._may_configure(i):
            return False
        await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
        return True

    async def _character_autocomplete(self, i: Interaction, current: str):
        names = [n for n in self.docs.character_names() if current.lower() in n.lower()]
        return [app_commands.Choice(name=n, value=n) for n in names[:25]]

    @app_commands.command(description="Optional: pin the bot to one character in this channel.")
    @app_commands.autocomplete(character=_character_autocomplete)
    async def pin(self, i: Interaction, character: str) -> None:
        if await self._denied(i):
            return
        settings = self.docs.channel(i.channel_id)
        settings.character = character.strip()
        self.docs.save_channel(i.channel_id, settings)
        known = "" if self.docs.character_sheet(character) else " No sheet on file, so I will improvise."
        await i.response.send_message(f"-# Pinned to **{settings.character}** here.{known}")

    @app_commands.command(description="Go back to choosing the speaker from the scene.")
    async def unpin(self, i: Interaction) -> None:
        if await self._denied(i):
            return
        settings = self.docs.channel(i.channel_id)
        settings.character = ""
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message("-# No pinned character. I will work out who should speak.")

    @app_commands.command(description="Keep a character for the players: I will not play them in this scene.")
    @app_commands.describe(character="The character I must not play until the scene ends or they are released.")
    @app_commands.autocomplete(character=_character_autocomplete)
    async def reserve(self, i: Interaction, character: str) -> None:
        if not character.strip():
            await i.response.send_message("-# Say which character.", ephemeral=True)
            return
        # Public and in small print: the others in the scene should know, and
        # the notice is not read as part of the scene.
        await i.response.send_message(
            f"-# {self._reserve(i.channel_id, character, '`/rp release`')}"[:2000],
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(description="Let me play a character again. Leave the name out to release all of them.")
    @app_commands.describe(character="Who to give back. Empty releases every character kept for the players here.")
    async def release(self, i: Interaction, character: str = "") -> None:
        await i.response.send_message(
            f"-# {self._release(i.channel_id, character)}"[:2000], allowed_mentions=discord.AllowedMentions.none()
        )

    @app_commands.command(description="Set how closely I keep to my notes in this channel.")
    @app_commands.choices(mode=STYLE_CHOICES)
    async def style(self, i: Interaction, mode: app_commands.Choice[str]) -> None:
        if await self._denied(i):
            return
        settings = self.docs.channel(i.channel_id)
        settings.style = mode.value
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message(f"-# Play style set to **{self._style(settings)}**.")

    @app_commands.command(description="Set how long replies are in this channel.")
    @app_commands.choices(mode=LENGTH_CHOICES)
    async def length(self, i: Interaction, mode: app_commands.Choice[str]) -> None:
        if await self._denied(i):
            return
        settings = self.docs.channel(i.channel_id)
        settings.length = mode.value
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message(f"-# Reply length set to **{mode.value}**.")

    @app_commands.command(description="Set when the bot replies in this channel.")
    @app_commands.choices(mode=RESPOND_CHOICES)
    async def respond(self, i: Interaction, mode: app_commands.Choice[str]) -> None:
        if access.in_dm(i):
            await i.response.send_message(
                "-# In a direct message I answer every message, so there is nothing to set here.", ephemeral=True)
            return
        if await self._denied(i):
            return
        settings = self.docs.channel(i.channel_id)
        settings.respond = mode.value
        self.docs.save_channel(i.channel_id, settings)
        await i.response.send_message(f"-# Reply mode set to **{mode.value}**.")

    @app_commands.command(name="start", description="Start a new scene here. Give an opening and I answer it.")
    @app_commands.describe(opening="How the scene opens. Leave empty and the next message here opens it instead.")
    async def start(self, i: Interaction, opening: str = "") -> None:
        private = access.in_dm(i)
        if not private and not self._in_scope(i.channel):
            await i.response.send_message("-# This channel is not set up for roleplay.", ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        if not private and settings.respond == "off":
            # Starting a scene turns replies on, which is a moderator's call
            # where they have been turned off.
            if not self._may_configure(i):
                await i.response.send_message(
                    "-# Replies are turned off in this channel. A moderator can turn them on with `/rp respond`, "
                    "or start the scene.", ephemeral=True)
                return
            settings.respond = "conversational"
            self.docs.save_channel(i.channel_id, settings)
        opening = " ".join(opening.split())[:MAX_OPENING]
        # Small print, so the notice itself is not read as part of the scene.
        # The opening is kept with the channel's settings and given to the
        # model as the scene's first line.
        notice = f"-# New scene, started by {i.user.display_name}." + (
            f"\n{opening}" if opening else " The next message here opens it."
        )
        await i.response.send_message(notice[:2000], allowed_mentions=discord.AllowedMentions.none())
        sent = await i.original_response()
        channel = await self._dm_channel(i) if private else i.channel
        self._begin_scene(channel, i.user.display_name, opening, sent.id)

    @app_commands.command(name="propose", description="Start a new scene from a setup: I write the opening post.")
    @app_commands.describe(setup="Who, where and what is going on, and who you will play. I write the opening from it.")
    async def propose(self, i: Interaction, setup: str) -> None:
        private = access.in_dm(i)
        if not private and not self._in_scope(i.channel):
            await i.response.send_message("-# This channel is not set up for roleplay.", ephemeral=True)
            return
        setup = " ".join(setup.split())[:MAX_OPENING]
        if not setup:
            await i.response.send_message("-# Say what the scene is: who, where, and what is going on.", ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        if not private and settings.respond == "off":
            if not self._may_configure(i):
                await i.response.send_message(
                    "-# Replies are turned off in this channel. A moderator can turn them on with `/rp respond`, "
                    "or start the scene.", ephemeral=True)
                return
            settings.respond = "conversational"
        # Small print, so that neither line is read as part of the scene.
        await i.response.send_message(
            f"-# New scene, proposed by {i.user.display_name}. I am writing the opening.\n-# Setup: {setup}"[:2000],
            allowed_mentions=discord.AllowedMentions.none(),
        )
        sent = await i.original_response()
        channel = await self._dm_channel(i) if private else i.channel
        self._stop_autoplay(channel.id)
        waiting = self._waiting.pop(channel.id, None)
        if waiting and not waiting.done():
            waiting.cancel()
        settings.mode = "rp"
        settings.scene_after, settings.scene_opening, settings.scene_by = getattr(sent, "id", 0), "", i.user.display_name
        settings.scene_open = settings.scene_auto = False
        settings.scene_setup, settings.reserved = setup, []
        self.docs.save_channel(channel.id, settings)
        self._since_bot.pop(channel.id, None)
        # "I'll play Rook" in a setup keeps Rook for the person, as it would said out of character.
        claims = ooc.directives(setup, self._playable(), self.docs.other_names(), addressed=True, bot_names=self._bot_names())
        for kind, name in claims.changes[:4]:
            if kind == ooc.RESERVE and name:
                self._reserve(channel.id, name, "`/rp release`")
        self._waiting[channel.id] = asyncio.create_task(self._open_scene(channel, i.user.display_name, setup))

    @app_commands.command(name="autoplay", description="In a direct message: I write both sides of a scene, a set number of posts at a time. For testing.")
    @app_commands.describe(
        messages="How many posts I write, counting both sides, before stopping to ask what next.",
        starter="The player's opening post. Leave this and setup empty and a box opens for them.",
        player="The character the player's side writes, if the starter or setup does not make it plain.",
        setup="In place of a starter: who, where and what is going on. I write the opening post from it.",
    )
    @app_commands.autocomplete(player=_character_autocomplete)
    async def autoplay(
        self, i: Interaction, messages: app_commands.Range[int, 1, 50], starter: str = "", player: str = "",
        setup: str = "",
    ) -> None:
        if not access.in_dm(i):
            await i.response.send_message("-# Autoplay is for a direct message with me, not for the server.", ephemeral=True)
            return
        if not self._may_autoplay(i.user.id):
            await i.response.send_message("-# Autoplay keeps the model busy for a long while, so it is the owner's to use.", ephemeral=True)
            return
        most = int(getattr(self.cfg.rp, "autoplay_max_messages", 20))
        count = max(1, min(int(messages), most))
        channel = await self._dm_channel(i)
        capped = f" (the most at a time is {most})" if count < messages else ""
        if not starter.strip() and not setup.strip():
            # A starter is what my side answers, and it can run to several lines: a box takes it.
            # Where a scene is already here, the box may be sent empty to carry that on.
            scene_here = bool((await self._scene_history(channel))[0])
            await i.response.send_modal(AutoplayForm(self, count, capped, player, scene_here))
            return
        # A command option is one line.
        await self._begin_autoplay(i, channel, count, capped, " ".join(starter.split()), player, setup)

    async def _begin_autoplay(
        self, i: Interaction, channel, count: int, capped: str, starter: str, player: str, setup: str = ""
    ) -> None:
        """Start autoplay from a starter or from a setup, or with neither carry on the scene already here.

        A starter is the player's opening post, and the bot's side answers
        it. A setup describes the scene, and the bot writes the opening
        itself before the two sides take turns. Given both, the starter
        opens the scene and the setup stays in force as a direction.
        """
        starter = starter.strip()[:MAX_OPENING]
        setup = " ".join(setup.split())[:MAX_OPENING]
        if not starter and not setup:
            if not (await self._scene_history(channel))[0]:
                await i.response.send_message(
                    "-# There is no scene here to carry on. Give a starter or a setup.", ephemeral=True)
                return
            await i.response.send_message(f"-# Autoplay: carrying the scene on for {count} posts{capped}.")
            self._start_autoplay(channel, count)
            return
        theirs = (self._known_character(player) or " ".join(player.split())[:80]) if player.strip() else ""
        as_whom = f" as **{theirs}**" if theirs else ""
        ending = "Send a message to step in, or `/conclude` to end it."
        if starter:
            notice = (f"-# Autoplay: a new scene, {count} posts{capped}. I write both sides: my own, and a player's"
                      f"{as_whom}, starting from this post of theirs. {ending}"
                      + (f"\n-# Setup: {setup}" if setup else "") + f"\n{starter}")
        else:
            notice = (f"-# Autoplay: a new scene from a setup, {count} posts{capped}. I write the opening, then both "
                      f"sides in turn: a player's{as_whom}, and my own. {ending}\n-# Setup: {setup}")
        await i.response.send_message(notice[:2000], allowed_mentions=discord.AllowedMentions.none())
        sent = await i.original_response()
        self._stop_autoplay(channel.id)
        waiting = self._waiting.pop(channel.id, None)
        if waiting and not waiting.done():
            waiting.cancel()
        settings = self.docs.channel(channel.id)
        settings.mode = "rp"
        # The starter is the player's first post. Whoever it is written from the
        # view of is theirs, so my own side answers as someone else.
        settings.scene_after, settings.scene_opening, settings.scene_by = getattr(sent, "id", 0), starter, i.user.display_name
        settings.scene_open, settings.scene_auto = False, True
        settings.scene_setup, settings.reserved = setup, [theirs] if theirs else []
        self.docs.save_channel(channel.id, settings)
        self._since_bot.pop(channel.id, None)
        if setup:
            # "The player is Rook" or "I will play Rook" in a setup keeps Rook for the player's side.
            claims = ooc.directives(setup, self._playable(), self.docs.other_names(), addressed=True, bot_names=self._bot_names())
            for kind, name in claims.changes[:4]:
                if kind == ooc.RESERVE and name:
                    self._reserve(channel.id, name, "`/rp release`")
        self._start_autoplay(channel, count, None if starter else (i.user.display_name, setup))

    @app_commands.command(name="content", description="Lift or re-enable the restriction on restricted notes in this channel.")
    @app_commands.choices(mode=CONTENT_CHOICES)
    async def content_level(self, i: Interaction, mode: app_commands.Choice[str]) -> None:
        if access.in_dm(i):
            # Otherwise anyone could lift the limit for themselves.
            await i.response.send_message(
                "-# Whether restricted notes are used in direct messages is the owner's setting. It cannot be "
                "changed from here.", ephemeral=True)
            return
        if await self._denied(i):
            return
        settings = self.docs.channel(i.channel_id)
        settings.content = mode.value
        self.docs.save_channel(i.channel_id, settings)
        level = content.explain(self.bot.place_kinds(i.channel), list(self.cfg.content.allow_restricted_in), mode.value)
        await i.response.send_message(f"-# From now on, {level}.")

    @app_commands.command(description="Show the roleplay setup for this channel.")
    async def status(self, i: Interaction) -> None:
        if access.in_dm(i):
            channel = await self._dm_channel(i)
            await i.response.send_message(f"-# {self._run_dm_command(channel, 'status', '')}"[:1900], ephemeral=True)
            return
        settings = self.docs.channel(i.channel_id)
        # The content level matters everywhere a command can be run, not only
        # where the bot roleplays: /discuss follows it too.
        level = content.explain(
            self.bot.place_kinds(i.channel), list(self.cfg.content.allow_restricted_in), settings.content
        )
        if not self._in_scope(i.channel):
            text = f"This channel is not set up for roleplay | {level}"
        else:
            who = f"pinned to **{settings.character}**" if settings.character else "speaker chosen from the scene"
            mode = "out of character (paused)" if settings.mode == "ooc" else "in character"
            text = (
                f"Replies: {settings.respond} | length: {settings.length} | style: {self._style(settings)} | "
                f"{who} | {mode} | {level}"
            )
            text += self._reserved_line(settings)
        await i.response.send_message(f"-# {text}", ephemeral=True)

    @app_commands.command(description="List the characters the bot has notes on.")
    async def characters(self, i: Interaction) -> None:
        names = self._playable()
        if not names:
            await i.response.send_message("-# No character sheets yet.", ephemeral=True)
            return
        kinds = self.docs.species_names()
        aside = [n for n in self.docs.character_names() if n not in names and n not in kinds]
        note = (
            f"\n-# Not played, because the name belongs to a person here: {', '.join(aside)}." if aside else ""
        )
        if kinds:
            note += f"\n-# Species, which are kinds of creature or people and not characters: {', '.join(kinds)}."
        await sharing.send_private(
            self.bot, i, f"**Characters the bot has notes on ({len(names)})**\n" + ", ".join(names) + note, "/rp characters"
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Roleplay(bot))
