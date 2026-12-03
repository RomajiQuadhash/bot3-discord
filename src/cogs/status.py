"""/status: what the bot is doing right now, for its owner, without going to the PC."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from discord import Interaction, app_commands
from discord.ext import commands

import sharing
from rp import content, status
from rp.docs import DocsStore
from services import keep_awake
from settings import resolve_path


class Status(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        # Cogs load as the bot starts, so this is when it started.
        self.started = time.time()

    def facts(self, channel=None) -> dict:
        bot, root = self.bot, self.docs.root
        collation = bot.get_cog("Collation")
        next_check = None
        if collation is not None and collation.periodic.next_iteration is not None:
            next_check = (collation.periodic.next_iteration - datetime.now(timezone.utc)).total_seconds()
        local = bot.settings.llm.backend == "local"
        activity = collation.activity() if collation is not None else None
        return {
            "now": time.time(),
            "started": self.started,
            "model": Path(bot.settings.llama.model).name if local else f"{bot.settings.llm.backend} (hosted)",
            "write_tps": getattr(getattr(bot.llm, "pace", None), "write_tps", None),
            "notes_model": bot.notes_llm.model if bot.notes_llm is not None and bot.notes_llm is not bot.llm else None,
            "notes_off": bool(getattr(collation, "off", False)),
            "keep_awake": keep_awake.held(),
            "replying": bot.reply_wanted.is_set(),
            "activity": activity,
            "queued": status.queued(root, activity[0] if activity else ""),
            "last_run_at": getattr(collation, "last_run_at", 0),
            "last_summary": getattr(collation, "last_summary", ""),
            "next_check": next_check,
            "characters": len(self.docs.character_names()),
            "species": (len(self.docs.species()), len(self.docs.species_names())),
            "worlds": len(self.docs.world_names()),
            "replies": status.replies_today(root),
            "problems": status.log_problems(root, self.started),
            "restricted": (
                *status.restricted_counts(root),
                content.explain(
                    bot.place_kinds(channel),
                    list(bot.settings.content.allow_restricted_in),
                    self.docs.channel(channel.id).content if channel is not None else "",
                ),
            ),
        }

    @app_commands.command(name="status", description="What the bot is doing right now (owner only).")
    async def status(self, i: Interaction) -> None:
        if i.user.id != self.bot.dev_id:
            await i.response.send_message("-# Only the bot's owner can do that.", ephemeral=True)
            return
        await sharing.send_private(self.bot, i, status.render(self.facts(i.channel)), "/status")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Status(bot))
