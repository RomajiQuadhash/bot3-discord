"""A short reminder of the commands, and a link to the written guide. The list itself is in rp.helptext."""
from __future__ import annotations

from discord import Interaction, app_commands
from discord.ext import commands

import access
import sharing
from rp import helptext

TOPIC_CHOICES = [
    app_commands.Choice(name=f"{topic}: {covers}"[:100], value=topic) for topic, (_, covers) in helptext.TOPICS.items()
]


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="help", description="The few commands most people need. With a topic: every command under it.")
    @app_commands.describe(topic="Show every command under one topic. Leave empty for the short list.")
    @app_commands.choices(topic=TOPIC_CHOICES)
    async def show_help(self, i: Interaction, topic: app_commands.Choice[str] | None = None) -> None:
        url = getattr(getattr(self.bot.settings, "help", None), "url", "")
        # Angle brackets keep Discord from adding a large preview under the link.
        guide = f"The full guide, with every command explained: <{url}>" if url else ""
        text = helptext.build(
            guide, dm=access.in_dm(i), owner=i.user.id == self.bot.dev_id, topic=topic.value if topic else ""
        )
        await sharing.send_private(self.bot, i, text, "/help" + (f" {topic.value}" if topic else ""))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Help(bot))
