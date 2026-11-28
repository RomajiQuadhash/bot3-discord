"""Private answers that the person who got them can afterwards show to everyone.

Discord cannot turn a message only one person sees into a public one, and
such a message cannot be replied to. So an answer worth sharing is sent with
a "Show everyone" button, and the last one each person received is
remembered for /reveal. Either way the bot posts a copy in the channel.

What is remembered lives in memory only and is gone after a restart.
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
BUTTON_SECONDS = 14 * 60  # Discord stops accepting edits to a private answer after 15 minutes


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


class ShareView(discord.ui.View):
    """The "Show everyone" button under a private answer."""

    def __init__(self, private: Private) -> None:
        super().__init__(timeout=BUTTON_SECONDS)
        self.private = private

    @discord.ui.button(label="Show everyone", style=discord.ButtonStyle.secondary)
    async def show(self, i: Interaction, button: discord.ui.Button) -> None:
        # Take the button away first, so it cannot be pressed twice.
        await i.response.edit_message(view=None)
        try:
            await post_publicly(i.channel.send, i.user.display_name, self.private)
        except discord.HTTPException:
            await i.followup.send("-# I am not able to post in this channel.", ephemeral=True)


async def send_private(bot, i: Interaction, text: str, source: str, *, followup: bool = False) -> None:
    """Answer privately, with a button to show everyone, and remember it for /reveal.

    `followup` is for a command that already told Discord it is thinking.
    """
    private = Private(text, source)
    remember(bot, i.user.id, text, source)
    options = {"ephemeral": True, "view": ShareView(private), "allowed_mentions": discord.AllowedMentions.none()}
    if len(text) > LIMIT:
        # Too long for one message: send it as a file. Sharing it posts the same file.
        options["file"] = discord.File(io.BytesIO(text.encode("utf-8")), filename="answer.md")
        text = "-# The answer is attached."
    if followup:
        await i.followup.send(text, **options)
    else:
        await i.response.send_message(text, **options)
