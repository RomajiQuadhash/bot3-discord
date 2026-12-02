"""What /help says, built from one table of the commands.

Each row names one command or a few that belong together, says what they do,
who may use them, whether they also work in a direct message, and which topic
they come under. `/help` alone shows the few commands most people need and
names the topics; `/help topic:` shows everything under one. Both are put
together from these rows, for the server and for a direct message, so there
is one place to change when a command is added. A test checks that every
command in the code has a row.
"""
from __future__ import annotations

from dataclasses import dataclass

EVERYONE, MODERATOR, OWNER = "everyone", "moderator", "owner"
SCENES, ASKING, CHANNEL, NOTES, UPKEEP = "scenes", "asking", "channel", "notes", "upkeep"


@dataclass(frozen=True)
class Row:
    commands: tuple[str, ...]  # as typed: "/rp start"
    does: str  # the rest of the sentence
    who: str = EVERYONE
    dm: bool = False  # also works in a direct message with the bot
    dm_only: bool = False  # has nothing to do on the server
    topic: str = SCENES
    key: bool = False  # one of the few shown by /help alone


# Each topic: what it is called in the list, and what it covers.
TOPICS = {
    SCENES: ("Scenes", "starting, steering and ending a scene"),
    ASKING: ("Asking and sharing", "questions about the world, sharing an answer, the bot's version"),
    CHANNEL: ("How it behaves in a channel", "reply length, play style, who speaks, when it replies"),
    NOTES: ("Its notes", "seeing, correcting and checking what it has on file"),
    UPKEEP: ("Keeping it running", "reading the server, rebuilding the notes, status and shutdown"),
}

ROWS = (
    # --- scenes
    Row(("/rp start",), "begins a new scene; give it an opening and the bot answers it.", dm=True, key=True),
    Row(("/rp propose",), "begins a new scene from a setup: say who, where and what is going on, and the bot "
        "writes the opening.", dm=True, key=True),
    Row(("/conclude",), "ends the scene, and lets you say how the writing was.", dm=True, key=True),
    Row(("/rp reserve", "/rp release"),
        'keep a character for the players for the scene, or give them back. Saying "the bot should not play X" '
        "out of character does the same.", dm=True),
    Row(("/rp status", "/rp characters"), "show the setup here, and who the bot has notes on.", dm=True),
    Row(("/rp world",), "sets the world a scene is in.", dm=True, dm_only=True),
    Row(("/rp autoplay",), "the bot writes both sides of a scene, a set number of posts at a time, for testing.",
        OWNER, dm=True, dm_only=True),
    # --- asking and sharing
    Row(("/discuss",), "answers a question about the world or a character from its notes, out of character.",
        topic=ASKING, key=True),
    Row(("/reveal",), "posts your last private answer in the channel, as **Show everyone** under an answer does.",
        topic=ASKING),
    Row(("/version",), "shows the bot's version and what changed in it.", dm=True, topic=ASKING),
    Row(("/help",), "shows the short list; with a topic, everything under it.", dm=True, topic=ASKING),
    # --- how it behaves in a channel
    Row(("/rp length", "/rp style"), "how long replies are, and how closely it keeps to its notes.",
        MODERATOR, dm=True, topic=CHANNEL),
    Row(("/rp pin", "/rp unpin"), "make it speak as one character, or let it choose again.",
        MODERATOR, dm=True, topic=CHANNEL),
    Row(("/rp respond",), "when it replies: when addressed, to keep a chat going, always, or never.",
        MODERATOR, topic=CHANNEL),
    Row(("/rp content",), "whether restricted notes are used in this channel.", MODERATOR, topic=CHANNEL),
    Row(("/guide",), "posts the guide to the bot in the channel set for it.", MODERATOR, topic=CHANNEL),
    # --- its notes
    Row(("/notes show", "/notes remove", "/notes edit", "/notes move", "/notes add", "/notes restrict",
         "/notes undo", "/notes removed", "/notes restore"), "see and correct what it has on file.",
        MODERATOR, topic=NOTES),
    Row(("/correct",), "after a `/discuss`, say what was wrong and it proposes changes to the notes.",
        MODERATOR, topic=NOTES),
    Row(("/notes check",), "judge notes picked at random, to see how good they are, and fix them as you go.",
        MODERATOR, topic=NOTES),
    Row(("/notes duplicates", "/notes merge"), "find and fold together one character filed under two names.",
        MODERATOR, topic=NOTES),
    Row(("/notes species", "/notes kind"), "names that are a kind of creature, not a character.",
        MODERATOR, topic=NOTES),
    # --- keeping it running
    Row(("/collate",), "reads new messages now, without waiting for the next round.", MODERATOR, topic=UPKEEP),
    Row(("/notes rebuild",), "reads the descriptions again, or everything, and rebuilds its notes from them.",
        MODERATOR, topic=UPKEEP),
    Row(("/notes sample",), "takes notes from part of the server into a side folder, to try a model out.",
        MODERATOR, topic=UPKEEP),
    Row(("/status", "/shutdown"), "what the bot is doing now, and stop it safely.", OWNER, dm=True, topic=UPKEEP),
    Row(("/add-version", "/unversioned"), "record a new version, and see what has been committed since the last.",
        OWNER, dm=True, topic=UPKEEP),
)

# Things that are not commands, said under a topic.
ALSO = {
    SCENES: "React to the bot's latest reply with 🔄 or 🔃 and it writes that reply again.",
}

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


def _here(dm: bool, owner: bool) -> list[Row]:
    """The rows for commands that work where the person is, and that they may be shown."""
    if dm:
        return [row for row in ROWS if row.dm and (row.who != OWNER or owner)]
    return [row for row in ROWS if not row.dm_only]


def topics(dm: bool = False, owner: bool = False) -> list[str]:
    """The topics that have something under them here, in order."""
    used = {row.topic for row in _here(dm, owner)}
    return [topic for topic in TOPICS if topic in used]


def _topic_list(dm: bool, owner: bool) -> str:
    rows = _here(dm, owner)
    lines = []
    for topic in topics(dm, owner):
        mine = [row for row in rows if row.topic == topic]
        # In a direct message nobody has a permission, so nothing is said of one.
        held = [who for who, word in ((MODERATOR, "moderators"), (OWNER, "owner")) if any(row.who == who for row in mine)]
        words = {MODERATOR: "moderators", OWNER: "owner"}
        whose = "" if dm or any(row.who == EVERYONE for row in mine) else f" ({', '.join(words[who] for who in held)})"
        lines.append(f"`{topic}`{whose}: {TOPICS[topic][1]}.")
    return "**More: `/help topic:`** and one of these.\n" + "\n".join(lines)


def build(guide: str = "", dm: bool = False, owner: bool = False, topic: str = "") -> str:
    """The help text for the server, or for a direct message.

    With no topic: where the bot replies, the few commands most people need,
    and the topics. With one: every command under it. In a direct message
    only the commands that work there are listed, with no mention of a
    permission nobody has there, and the owner's commands are shown to the
    owner alone.
    """
    rows = _here(dm, owner)
    if topic in TOPICS:
        mine = [row for row in rows if row.topic == topic]
        parts = [f"**{TOPICS[topic][0]}**"]
        if not mine:
            return parts[0] + "\nNothing under this works in a direct message. Run `/help` on the server."
        first = [_line(row) for row in mine if row.who == EVERYONE or (dm and row.who == MODERATOR)]
        if topic in ALSO:
            first.append(ALSO[topic])
        if first:
            parts[0] += "\n" + "\n".join(first)
        for who in (MODERATOR, OWNER):
            lines = [_line(row) for row in mine if row.who == who and not (dm and who == MODERATOR)]
            if lines:
                parts.append(HEADINGS[who] + "\n" + "\n".join(lines))
        parts.append("-# `/help` alone shows the short list and the other topics." + (f" {guide}" if guide else ""))
        return "\n\n".join(parts)

    parts = ["**Using this bot**" + (f"\n{guide}" if guide else "")]
    key = [_line(row) for row in rows if row.key]
    parts.append((IN_A_DM if dm else IN_A_CHANNEL) + "\n" + "\n".join(key))
    parts.append(_topic_list(dm, owner))
    if not dm:
        parts.append("-# Answers are private. In a direct message with the bot, a shorter set of these works: run `/help` there.")
    return "\n\n".join(parts)


def listed() -> set[str]:
    """Every command the table has a row for."""
    return {command for row in ROWS for command in row.commands}
