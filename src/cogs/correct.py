"""/correct: fix the notes behind the last /discuss answer, in plain words."""
from __future__ import annotations

import logging

import discord
from discord import Interaction, app_commands
from discord.ext import commands

import access
from rp import correct, notes
from rp.cast import find_characters
from rp.collate import parse_json_reply
from rp.docs import DocsStore
from services.llm import GenParams
from settings import resolve_path

MAX_CORRECTION = 400


class ApplyView(discord.ui.View):
    """Apply and Cancel under a proposed correction."""

    def __init__(self, docs: DocsStore, changes: list[dict], reason: str) -> None:
        super().__init__(timeout=14 * 60)
        self.docs, self.changes, self.reason = docs, changes, reason

    @discord.ui.button(label="Apply", style=discord.ButtonStyle.primary)
    async def apply(self, i: Interaction, button: discord.ui.Button) -> None:
        done = notes.apply_changes(self.docs, self.changes, self.reason)
        if done:
            text = correct.preview(done, applied=True)
            skipped = len(self.changes) - len(done)
            if skipped:
                text += f"\n-# {skipped} could not be applied: the note had already changed."
        else:
            text = "-# Nothing was changed: the notes had already changed since the answer."
        await i.response.edit_message(content=text[:2000], view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, i: Interaction, button: discord.ui.Button) -> None:
        await i.response.edit_message(content="-# Nothing was changed.", view=None)


class Correct(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.logger = logging.getLogger(__name__)

    @app_commands.command(name="correct", description="Fix the notes behind your last /discuss answer, in plain words.")
    @app_commands.describe(correction="What was wrong, and what is right. One or two sentences.")
    async def correct(self, i: Interaction, correction: str) -> None:
        if await access.server_only(i):
            return
        if not access.is_moderator(self.bot, i):
            await i.response.send_message(
                "-# Correcting the notes needs the Manage Messages permission. Tell a moderator what is wrong.",
                ephemeral=True)
            return
        discussion = correct.last(self.bot, i.user.id)
        if discussion is None:
            await i.response.send_message(
                "-# Ask something with `/discuss` first. `/correct` fixes the notes behind your last answer, "
                "which the bot remembers until it is restarted.", ephemeral=True)
            return
        correction = " ".join(correction.split())[:MAX_CORRECTION]
        await i.response.defer(ephemeral=True, thinking=True)

        named = [name for _, name in find_characters(self.docs.character_names(), correction, self.docs.other_names())]
        offered = correct.offered_names(discussion, named)
        messages = correct.build_messages(discussion, correction, offered)
        with self.bot.reply_priority():
            async with self.bot.llm_lock:
                try:
                    result = await self.bot.llm.chat(
                        messages,
                        GenParams(max_tokens=correct.MAX_TOKENS, temperature=0.2, top_p=0.9, repeat_penalty=1.0,
                                  json_schema=correct.SCHEMA),
                    )
                except Exception:
                    self.logger.exception("Failed to work out a correction")
                    await i.followup.send("-# The model could not work that out just now. Try again in a moment.", ephemeral=True)
                    return

        changes, why = correct.read_changes(parse_json_reply(result.text), discussion, offered)
        if not changes:
            await i.followup.send(
                f"-# {why} Nothing was changed. You can fix it by hand: `/notes show` a sheet the answer "
                "drew on, then `/notes edit`, `remove` or `add`.", ephemeral=True)
            return
        view = ApplyView(self.docs, changes, f"corrected after /discuss: {correction}")
        await i.followup.send(correct.preview(changes), view=view, ephemeral=True,
                              allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Correct(bot))
