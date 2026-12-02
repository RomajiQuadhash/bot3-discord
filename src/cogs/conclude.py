"""/conclude: end the scene here and say how the writing was."""
from __future__ import annotations

from discord import Interaction, app_commands
from discord.ext import commands

from cogs.roleplay import MAX_FEEDBACK, FeedbackForm


class Conclude(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    def _roleplay(self):
        # Found by something only the roleplay cog has. This cog has a "conclude" of its own: the command.
        return next((cog for cog in self.bot.cogs.values() if hasattr(cog, "_end_scene")), None)

    @app_commands.command(name="conclude", description="End the scene here, and say how the writing was.")
    @app_commands.describe(
        feedback="What you thought of the writing: style, pace, voice, length. Leave empty and a box opens for it."
    )
    async def conclude(self, i: Interaction, feedback: str = "") -> None:
        roleplay = self._roleplay()
        if roleplay is None:
            await i.response.send_message("-# Roleplay is not running.", ephemeral=True)
        elif feedback.strip():
            await roleplay.conclude(i, feedback[:MAX_FEEDBACK])
        else:
            # A box takes several lines, which a command option cannot. Closing it leaves the scene as it is.
            await i.response.send_modal(FeedbackForm(roleplay))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Conclude(bot))
