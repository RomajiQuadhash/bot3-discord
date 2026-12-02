"""/version shows the bot's version and release notes; /add-version records one and /unversioned says what
has been committed since (both owner only)."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord import Interaction, app_commands
from discord.ext import commands

import sharing
from rp import gitlog, versions
from rp.docs import DocsStore
from settings import ROOT, resolve_path

logger = logging.getLogger(__name__)


async def _record(bot: commands.Bot, docs: DocsStore, number: str, notes: str) -> str:
    """Record a version, announce it if it is new, and say what happened."""
    number = " ".join(number.split())
    # The code this version is recorded on, so that /unversioned can count what has changed since.
    if versions.add(docs, number, notes, await asyncio.to_thread(gitlog.head, ROOT)):
        # A correction to a version already announced is not announced again.
        return f"Release notes for version **{number}** replaced. It keeps its place in the history."
    logger.info("A version was recorded from Discord")
    reply = f"Version **{number}** recorded. It is now the current version."
    channel = bot.notice_channel()
    if channel is None:
        return reply + " There is no status channel to post it in."
    try:
        await channel.send(
            versions.announcement(versions.find(docs, number))[:2000],
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException as e:
        logger.warning(f"Could not post the new version: {e}")
        return reply + f" It could not be posted in {channel.mention}; the log has the reason."
    return reply + f" Posted in {channel.mention}."


class NotesForm(discord.ui.Modal):
    """A box for release notes of several lines, which a command option cannot hold."""

    def __init__(self, bot: commands.Bot, docs: DocsStore, number: str, existing: str) -> None:
        super().__init__(title=f"Release notes for {number}"[:45])
        self.bot, self.docs, self.number = bot, docs, number
        self.notes = discord.ui.TextInput(
            label="Release notes",
            style=discord.TextStyle.paragraph,
            default=existing or None,
            placeholder="- What changed in this version, one line each",
            max_length=versions.MAX_NOTES,
            required=False,
        )
        self.add_item(self.notes)

    async def on_submit(self, i: Interaction) -> None:
        reply = await _record(self.bot, self.docs, self.number, self.notes.value or "")
        await i.response.send_message(f"-# {reply}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class Version(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))

    async def _numbers(self, i: Interaction, current: str):
        # Newest first, so the likeliest choices are at the top.
        known = [e["version"] for e in reversed(versions.history(self.docs))]
        hits = [n for n in known if current.casefold() in n.casefold()]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in hits[:25]]

    @app_commands.command(name="version", description="Show the bot's version and its release notes.")
    @app_commands.describe(number="An earlier version to show the release notes for. Leave empty for the current one.")
    @app_commands.autocomplete(number=_numbers)
    async def version(self, i: Interaction, number: str = "") -> None:
        entry = versions.find(self.docs, number)
        history = versions.history(self.docs)
        if entry:
            text = versions.describe(entry, current=entry == history[-1])
            await sharing.send_private(self.bot, i, text[:2000], "/version")
            return
        elif not history:
            text = "-# No version has been recorded yet."
        else:
            # Newest first, as many as fit in one message.
            known = ", ".join(e["version"] for e in reversed(history))
            text = f"-# There is no version **{number.strip()[:60]}** on record. Known versions: {known}"
        await i.response.send_message(text[:2000], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="add-version", description="Record a new version and its release notes (owner only).")
    @app_commands.describe(
        number="The version, e.g. 1.2. Any text will do.",
        notes="Release notes on one line (\\n starts a new line). Leave empty to type them in a box.",
    )
    async def add_version(self, i: Interaction, number: str, notes: str = "") -> None:
        if i.user.id != self.bot.dev_id:
            await i.response.send_message("-# Only the bot's owner can do that.", ephemeral=True)
            return
        number = " ".join(number.split())
        if not number or len(number) > versions.MAX_NUMBER:
            await i.response.send_message(
                f"-# A version number needs between 1 and {versions.MAX_NUMBER} characters.", ephemeral=True)
            return
        if len(notes) > versions.MAX_NOTES:
            await i.response.send_message(
                f"-# Those notes are {len(notes)} characters; the most that fits is {versions.MAX_NOTES}. "
                "Nothing was recorded.", ephemeral=True)
            return
        if not notes.strip():
            existing = versions.find(self.docs, number)
            await i.response.send_modal(NotesForm(self.bot, self.docs, number, existing["notes"] if existing else ""))
            return
        # A command option is a single line, so a typed "\n" stands for a line break.
        reply = await _record(self.bot, self.docs, number, notes.replace("\\n", "\n"))
        await i.response.send_message(f"-# {reply}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="unversioned", description="What has been committed since the current version was recorded (owner only).")
    async def unversioned(self, i: Interaction) -> None:
        if i.user.id != self.bot.dev_id:
            await i.response.send_message("-# Only the bot's owner can do that.", ephemeral=True)
            return
        entry = versions.find(self.docs)
        found = await asyncio.to_thread(
            gitlog.since, ROOT, (entry or {}).get("commit", ""), (entry or {}).get("added", "")
        ) if entry else None
        await i.response.send_message(
            versions.unversioned(entry, found)[:2000], ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Version(bot))
