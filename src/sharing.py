"""Private answers that the person who got them can afterwards show to everyone.

Discord cannot turn a message only one person sees into a public one, and
such a message cannot be replied to. So an answer worth sharing is sent with
a "Show everyone" button, and the last one each person received is
remembered for /reveal. Either way the bot posts a copy in the channel.

The button needs no memory and keeps working after a restart. What /reveal
remembers lives in memory only, and is gone after one.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import discord
from discord import Interaction

LIMIT = 2000
# Longer than this, a shared answer is posted as an attached file rather than
# as a run of messages.
INLINE_LIMIT = 3800


@dataclass
class Private:
    text: str
    source: str  # the command that produced it, e.g. "/discuss"


def _store(bot) -> dict[int, Private]:
    return bot.__dict__.setdefault("private_answers", {})


def remember(bot, user_id: int, text: str, source: str) -> None:
    _store(bot)[user_id] = Private(text, source)


def last(bot, user_id: int) -> Private | None:
    return _store(bot).get(user_id)


def public_chunks(name: str, private: Private) -> list[str]:
    """The answer as public messages. Every one opens with a small-print line.

    That line says who shared it, and it is also how the roleplay side tells
    these apart from the bot speaking as a character: it skips the bot's own
    messages that begin with small print.
    """
    # Lines, with any line too long for one message cut into pieces.
    widest = LIMIT - 200
    pieces: list[str] = []
    for line in private.text.splitlines() or [""]:
        pieces += [line[k : k + widest] for k in range(0, len(line), widest)] or [""]
    chunks, current = [], f"-# Shared by {name} from {private.source[:80]}"
    for piece in pieces:
        if len(current) + len(piece) + 1 > LIMIT:
            chunks.append(current)
            current = "-# (continued)"
        current += "\n" + piece
    chunks.append(current)
    return chunks


async def post_publicly(send, name: str, private: Private) -> None:
    """Post a remembered answer with `send`, a function that takes the same arguments as channel.send."""
    quiet = discord.AllowedMentions.none()
    if len(private.text) > INLINE_LIMIT:
        file = discord.File(io.BytesIO(private.text.encode("utf-8")), filename="shared.md")
        await send(f"-# Shared by {name} from {private.source}. It is attached.", file=file, allowed_mentions=quiet)
        return
    for chunk in public_chunks(name, private):
        await send(chunk, allowed_mentions=quiet)


class ShareButton(discord.ui.DynamicItem[discord.ui.Button], template=r"share\|(?P<source>.*)"):
    """The "Show everyone" button under a private answer.

    It keeps nothing in memory. The command the answer came from is carried
    in the button's own ID, and the answer is read back from the message the
    button sits under. So it works however old the answer is, and after the
    bot has been restarted, where a button tied to a stored answer would fail
    with Discord's "did not respond in time".
    """

    def __init__(self, source: str) -> None:
        self.source = source
        super().__init__(
            discord.ui.Button(
                label="Show everyone", style=discord.ButtonStyle.secondary, custom_id=f"share|{source[:90]}"
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: Interaction, item: discord.ui.Button, match, /):
        return cls(match["source"])

    async def callback(self, i: Interaction) -> None:
        message = i.message
        text = message.content if message else ""
        if message and message.attachments:
            # A long answer was sent as a file: share what is in the file.
            text = (await message.attachments[0].read()).decode("utf-8", errors="replace")
        # Take the button away first, so it cannot be pressed twice.
        await i.response.edit_message(view=None)
        if not text.strip():
            await i.followup.send("-# There is nothing under that button to show.", ephemeral=True)
            return
        try:
            await post_publicly(i.channel.send, i.user.display_name, Private(text, self.source))
        except discord.HTTPException:
            await i.followup.send("-# I am not able to post in this channel.", ephemeral=True)


def share_view(source: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ShareButton(source))
    return view


async def send_private(bot, i: Interaction, text: str, source: str, *, followup: bool = False) -> None:
    """Answer privately, with a button to show everyone, and remember it for /reveal.

    `followup` is for a command that already told Discord it is thinking.
    """
    private = Private(text, source)
    options = {"ephemeral": True, "allowed_mentions": discord.AllowedMentions.none()}
    if getattr(i, "guild_id", None) is not None or getattr(i, "guild", None) is not None:
        # In a direct message there is nobody else to show it to: no button,
        # and nothing kept for /reveal.
        remember(bot, i.user.id, text, source)
        options["view"] = share_view(source)
    if len(text) > LIMIT:
        # Too long for one message: send it as a file. Sharing it posts the same file.
        options["file"] = discord.File(io.BytesIO(text.encode("utf-8")), filename="answer.md")
        text = "-# The answer is attached."
    if followup:
        await i.followup.send(text, **options)
    else:
        await i.response.send_message(text, **options)
