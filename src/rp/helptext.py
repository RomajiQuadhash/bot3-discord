"""What /help says, built from one table of the commands.

Each row names one command or a few that belong together, says what they do,
who may use them, and whether they also work in a direct message. The help
shown on the server and the help shown in a direct message are both put
together from these rows, so there is one place to change when a command is
added. A test checks that every command in the code has a row.
"""
from __future__ import annotations

from dataclasses import dataclass

EVERYONE, MODERATOR, OWNER = "everyone", "moderator", "owner"


@dataclass(frozen=True)
class Row:
    commands: tuple[str, ...]  # as typed: "/rp start"
    does: str  # the rest of the sentence
    who: str = EVERYONE
    dm: bool = False  # also works in a direct message with the bot
    dm_only: bool = False  # has nothing to do on the server


ROWS = (
    Row(("/rp start", "/rp propose", "/conclude"), "start a scene with your opening, or a setup the bot opens; "
        "end one with feedback.", dm=True),
    Row(("/rp autoplay",), "the bot writes a scene alone, a set number of posts at a time.", OWNER, dm=True, dm_only=True),
    Row(("/rp reserve", "/rp release"),
        'keep a character for the players for the scene, or give them back. Saying "the bot should not play X" '
        "out of character does the same.", dm=True),
    Row(("/rp status", "/rp characters"), "show the setup here, and who the bot has notes on.", dm=True),
    Row(("/rp world",), "sets the world a scene is in.", dm=True, dm_only=True),
    Row(("/discuss",), "answers a question about the world or a character from its notes, out of character."),
    Row(("/version", "/help"), "show the bot's version and what changed, and this list.", dm=True),
    Row(("/reveal",), "posts your last private answer in the channel."),
    Row(("/rp length", "/rp style", "/rp pin", "/rp unpin"),
        "how long replies are, how closely it keeps to its notes, and whether it speaks as one character.",
        MODERATOR, dm=True),
    Row(("/rp respond", "/rp content"), "when it replies in a channel, and whether restricted notes are used there.",
        MODERATOR),
    Row(("/correct",), "after a `/discuss`, say what was wrong and it proposes changes to the notes.", MODERATOR),
    Row(("/notes show", "/notes remove", "/notes edit", "/notes move", "/notes add", "/notes restrict",
         "/notes undo", "/notes removed", "/notes restore"), "see and correct what it has on file.", MODERATOR),
    Row(("/notes duplicates", "/notes merge"), "one character filed under two names.", MODERATOR),
    Row(("/notes check",), "judge notes picked at random, to see how good they are.", MODERATOR),
    Row(("/notes species", "/notes kind"), "names that are a kind of creature, not a character.", MODERATOR),
    Row(("/collate", "/notes rebuild", "/notes sample", "/guide"),
        "read new messages now, re-read the descriptions, try a sample, post the guide.", MODERATOR),
    Row(("/status", "/add-version", "/shutdown"),
        "what the bot is doing now, record a new version, stop it safely.", OWNER, dm=True),
)

IN_A_CHANNEL = (
    "**In a roleplay channel** it replies when one of its characters is named, when it is mentioned or "
    "replied to, and to keep an exchange going. It never speaks for a character a person is playing."
)
IN_A_DM = (
    "**In a direct message** every message is part of a private scene with the bot, and it answers each one. "
    "Name a character to talk to them. Commands that work on the server's shared notes are not available here."
)
HEADINGS = {MODERATOR: "**With the Manage Messages permission**", OWNER: "**Owner only**"}


def _names(commands: tuple[str, ...]) -> str:
    """`/notes show`, `remove`, `edit`: the group is written once."""
    shown, group = [], None
    for command in commands:
        head, _, rest = command.partition(" ")
        shown.append(f"`{rest}`" if rest and head == group else f"`{command}`")
        group = head if rest else None
    return ", ".join(shown)


def _line(row: Row) -> str:
    return f"{_names(row.commands)}: {row.does}"


def build(guide: str = "", dm: bool = False, owner: bool = False) -> str:
    """The help text for the server, or for a direct message.

    In a direct message only the commands that work there are listed, with
    no mention of a permission nobody has there, and the owner's commands
    are shown to the owner alone.
    """
    parts = ["**Using this bot**" + (f"\n{guide}" if guide else "")]
    if dm:
        rows = [row for row in ROWS if row.dm and (row.who != OWNER or owner)]
        parts.append(IN_A_DM + "\n" + "\n".join(_line(row) for row in rows if row.who != OWNER))
        if owner:
            parts.append(HEADINGS[OWNER] + "\n" + "\n".join(_line(row) for row in rows if row.who == OWNER))
        return "\n\n".join(parts)
    rows = [row for row in ROWS if not row.dm_only]
    parts.append(IN_A_CHANNEL + "\n" + "\n".join(_line(row) for row in rows if row.who == EVERYONE))
    for who in (MODERATOR, OWNER):
        parts.append(HEADINGS[who] + "\n" + "\n".join(_line(row) for row in rows if row.who == who))
    parts.append("-# Answers are private. In a direct message with the bot, a shorter set of these works: run `/help` there.")
    return "\n\n".join(parts)


def listed() -> set[str]:
    """Every command the table has a row for."""
    return {command for row in ROWS for command in row.commands}
