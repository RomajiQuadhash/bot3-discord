"""Let the server's owner correct the bot's notes from Discord.

All of these answer privately (only the person who ran the command sees the
reply) and need the Manage Messages permission or to be the configured owner.
"""
from __future__ import annotations

import io
import json
import logging

import discord
from discord import Interaction, app_commands
from discord.ext import commands

from rp import notes
from rp.docs import DocsStore
from settings import resolve_path


class Notes(commands.GroupCog, name="notes"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.logger = logging.getLogger(__name__)

    async def _denied(self, i: Interaction) -> bool:
        if i.user.guild_permissions.manage_messages or i.user.id == self.bot.dev_id:
            return False
        await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
        return True

    async def _names(self, i: Interaction, current: str):
        names = self.docs.character_names() + [f"world: {w}" for w in self.docs.world_names()] + ["world: general"]
        hits = [n for n in names if current.lower() in n.lower()]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in hits[:25]]

    @app_commands.command(description="Show the bot's notes on a character or world, numbered.")
    @app_commands.describe(name="A character, or 'world: Name' for a world's notes")
    @app_commands.autocomplete(name=_names)
    async def show(self, i: Interaction, name: str) -> None:
        if await self._denied(i):
            return
        path, _ = notes.target_path(self.docs, name)
        text = notes.describe(path, limit=100_000)
        if len(text) <= 1900:
            await i.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            # Too long for one message: send the numbered list as a file.
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename="notes.md")
            await i.response.send_message("-# The numbered notes are attached.", file=file, ephemeral=True)

    @app_commands.command(description="Remove a wrong note. The bot will not file it there again.")
    @app_commands.describe(name="Character, or 'world: Name'", number="The note's number from /notes show",
                           reason="Optional: why it is wrong")
    @app_commands.autocomplete(name=_names)
    async def remove(self, i: Interaction, name: str, number: int, reason: str = "") -> None:
        if await self._denied(i):
            return
        removed = notes.remove_note(self.docs, name, number, reason)
        reply = f"Removed from **{name}**: {removed}" if removed else "There is no note with that number. Check /notes show."
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Move a note that is about someone else to their sheet.")
    @app_commands.describe(name="Where the note is now", number="The note's number from /notes show",
                           to="Character it belongs to, or 'world: Name'")
    @app_commands.autocomplete(name=_names, to=_names)
    async def move(self, i: Interaction, name: str, number: int, to: str) -> None:
        if await self._denied(i):
            return
        moved = notes.move_note(self.docs, name, number, to)
        reply = f"Moved from **{name}** to **{to}**: {moved}" if moved else "There is no note with that number. Check /notes show."
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Reword a note that is nearly right. Your wording replaces the bot's.")
    @app_commands.describe(name="Character, or 'world: Name'", number="The note's number from /notes show",
                           text="The corrected note, as one sentence")
    @app_commands.autocomplete(name=_names)
    async def edit(self, i: Interaction, name: str, number: int, text: str) -> None:
        if await self._denied(i):
            return
        old = notes.edit_note(self.docs, name, number, text)
        reply = (
            f"Reworded on **{name}**. Was: {old} Now: {' '.join(text.split())}"
            if old else "There is no note with that number. Check /notes show."
        )
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Add a note in your own words. It outranks what the bot gathered.")
    @app_commands.describe(name="Character, or 'world: Name'", text="The fact, as one sentence")
    @app_commands.autocomplete(name=_names)
    async def add(self, i: Interaction, name: str, text: str) -> None:
        if await self._denied(i):
            return
        notes.add_note(self.docs, name, text)
        await i.response.send_message(f"-# Added to **{name}** under Owner's notes."[:1900], ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Fold one character's sheet into another's (for duplicates).")
    @app_commands.describe(source="The duplicate sheet, which is emptied and set aside", into="The sheet to keep")
    @app_commands.autocomplete(source=_names, into=_names)
    async def merge(self, i: Interaction, source: str, into: str) -> None:
        if await self._denied(i):
            return
        moved = notes.merge_sheets(self.docs, source, into)
        reply = (
            f"Merged **{source}** into **{into}**: {moved} notes carried over. The old sheet was set aside, not deleted."
            if moved is not None else "Could not find that sheet, or the two names are the same sheet."
        )
        await i.response.send_message(f"-# {reply}"[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="List sheets that look like the same character, for merging.")
    async def duplicates(self, i: Interaction) -> None:
        if await self._denied(i):
            return
        pairs = notes.find_duplicates(self.docs)
        if not pairs:
            await i.response.send_message("-# No likely duplicates found.", ephemeral=True)
            return
        lines = [f"{len(pairs)} likely duplicates. Nothing has been merged. To merge one, run "
                 "`/notes merge` with the second name as source and the first as into.\n"]
        lines += [f"- keep **{keep}**, fold in **{dup}** ({why})" for keep, dup, why in pairs]
        text = "\n".join(lines)
        if len(text) <= 1900:
            await i.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename="duplicates.md")
            await i.response.send_message("-# The list is attached.", file=file, ephemeral=True)

    @app_commands.command(description="Re-read the description channels from scratch, e.g. after editing them.")
    async def rebuild(self, i: Interaction) -> None:
        if await self._denied(i):
            return
        queue_path = self.docs.root / "state" / "after-scan.json"
        queue = json.loads(queue_path.read_text(encoding="utf-8")) if queue_path.exists() else {}
        queue["rebuild_canon"] = True
        queue_path.write_text(json.dumps(queue), encoding="utf-8")
        await i.response.send_message(
            "-# Queued. The bot rebuilds its notes from the description channels after its next "
            "routine read, and posts a line here when it has finished.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Notes(bot))
