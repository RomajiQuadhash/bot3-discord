"""A short reminder of the commands, and a link to the written guide."""
from __future__ import annotations

from discord import Interaction, app_commands
from discord.ext import commands

import sharing

SUMMARY = """\
**Using this bot**
{guide}
**In a roleplay channel** it replies when one of its characters is named, when it is mentioned or replied to, and to keep an exchange going. It never speaks for a character a person is playing.
`/rp start` begins a new scene; give it an opening and the bot answers it. `/rp reserve` keeps a character for the players for the scene (`/rp release` undoes it); saying "the bot should not play X" out of character does the same. `/rp status` shows this channel's setup. `/rp characters` lists who it has notes on.
`/discuss` answers a question about the world or a character from its notes, out of character.
`/version` shows the bot's version and what changed in it.
Answers are private. **Show everyone** under an answer, or `/reveal` for the last one, posts it in the channel.

**With the Manage Messages permission**
`/rp respond`, `/rp length`, `/rp style`, `/rp pin`, `/rp unpin`: how it behaves in this channel.
`/rp content`: lift or re-enable the restriction on restricted notes here. `/notes restrict` marks notes as restricted.
`/correct` after a `/discuss`: say what was wrong, and it proposes the changes to the notes behind that answer.
`/notes show`, then `/notes remove`, `edit`, `move`, `add`, `undo`, `restore`: correct what it has on file.
`/notes duplicates` and `/notes merge`: one character filed under two names.
`/collate` reads new messages now. `/notes rebuild` re-reads the descriptions. `/guide` posts the guide.

**Owner only**
`/status` says what the bot is doing right now. `/add-version` records a new version and its release notes. `/shutdown` stops the bot safely."""


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="help", description="What this bot's commands do, and where the full guide is.")
    async def show_help(self, i: Interaction) -> None:
        url = getattr(getattr(self.bot.settings, "help", None), "url", "")
        # Angle brackets keep Discord from adding a large preview under the link.
        guide = f"The full guide, with every command explained: <{url}>\n" if url else ""
        await sharing.send_private(self.bot, i, SUMMARY.format(guide=guide), "/help")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Help(bot))
