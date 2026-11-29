"""/reveal: show everyone the last private answer the bot gave you."""
from __future__ import annotations

import discord
from discord import Interaction, app_commands
from discord.ext import commands

import access
import sharing


class Reveal(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="reveal", description="Show everyone the last private answer the bot gave you.")
    # Not offered in a direct message: there is nobody there to show.
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    async def reveal(self, i: Interaction) -> None:
        if access.in_dm(i):
            await i.response.send_message("-# That is for the server: there is nobody else here to show.", ephemeral=True)
            return
        private = sharing.last(self.bot, i.user.id)
        if private is None:
            await i.response.send_message(
                "-# There is no private answer of yours to show. The bot remembers the last one from "
                "`/discuss`, `/version`, `/help`, `/rp characters` or `/notes show`, until it is restarted.",
                ephemeral=True,
            )
            return

        # The first message answers the command, so it shows who ran it; the rest follow it.
        first = True

        async def send(text: str, **options) -> None:
            nonlocal first
            if first:
                first = False
                await i.response.send_message(text, **options)
            else:
                await i.followup.send(text, **options)

        try:
            await sharing.post_publicly(send, i.user.display_name, private)
        except discord.HTTPException:
            await i.followup.send("-# I am not able to post that here.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Reveal(bot))
