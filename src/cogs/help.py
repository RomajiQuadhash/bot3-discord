"""A short reminder of the commands, and a link to the written guide."""
from __future__ import annotations

from discord import Interaction, app_commands
from discord.ext import commands

SUMMARY = """\
**Using this bot**
{guide}
**In a roleplay channel** it replies when one of its characters is named, when it is mentioned or replied to, and to keep an exchange going. It never speaks for a character a person is playing.
`/rp status` shows this channel's setup. `/rp characters` lists who it has notes on.
`/version` shows the bot's version and what changed in it.

**With the Manage Messages permission**
`/rp respond`, `/rp length`, `/rp pin`, `/rp unpin`: how it behaves in this channel.
`/notes show`, then `/notes remove`, `edit`, `move`, `add`, `undo`, `restore`: correct what it has on file.
`/notes duplicates` and `/notes merge`: one character filed under two names.
`/collate` reads new messages now. `/notes rebuild` re-reads the descriptions. `/guide` posts the guide.

**Owner only**
`/add-version` records a new version and its release notes. `/shutdown` stops the bot safely."""


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="help", description="What this bot's commands do, and where the full guide is.")
    async def show_help(self, i: Interaction) -> None:
        url = getattr(getattr(self.bot.settings, "help", None), "url", "")
        # Angle brackets keep Discord from adding a large preview under the link.
        guide = f"The full guide, with every command explained: <{url}>\n" if url else ""
        await i.response.send_message(SUMMARY.format(guide=guide), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Help(bot))
