"""Telling roleplay from out-of-character talk, without asking the model.

Three things take a message out of the roleplay:

- It says so itself: it starts with a usual marker ("((", "[[", "//",
  "ooc"), or the whole message sits inside one pair of round brackets.
- The channel has been switched to out-of-character talk with the toggle
  marker, until the marker is used again. That is kept with the channel's
  settings; this module only recognises the marker.
- It is part of a run of several messages in a row that read as chat.

The first two decide whether the bot replies. The last is a guess, made from
surface signs, and is used only when taking notes, to keep chatter out of
them: a wrong guess there costs a note or two, where in a live scene it
would make the bot fall silent for no visible reason. It is deliberately
hard to trigger: every message in the run must show a sign of chat and no
sign of roleplay. Plain narration shows neither, so it never counts.
"""
from __future__ import annotations

import re

from rp.cast import find_mentions

_MARKED = re.compile(r"\s*(\(\(|\[\[|//|ooc\b)", re.IGNORECASE)
# *does a thing* or _does a thing_
_ACTION = re.compile(r"(\*[^*\n]+\*|(?<!\w)_[^_\n]+_(?!\w))")
# "spoken words", in straight or curly quotes
_SPEECH = re.compile(r"[\"“”«»][^\"“”«»\n]{2,}[\"“”«»]")
# Links, mentions of people or channels, custom emoji, and the shorthand of chat.
_CHAT = re.compile(
    r"(https?://|<@[!&]?\d+>|<#\d+>|<a?:\w+:\d+>|(?<![\w.])[@#]\w+|"
    r"\b(lol|lmao|rofl|brb|gtg|afk|idk|tbh|omg|irl|imo|ngl|haha+|hehe+|xd)\b)",
    re.IGNORECASE,
)


def enclosed(text: str) -> bool:
    """Whether the whole message sits inside one pair of round brackets.

    "(back in five)" is; "(sighs) Fine." and "(one) and (two)" are not.
    """
    text = text.strip()
    if len(text) < 3 or text[0] != "(" or text[-1] != ")":
        return False
    depth = 0
    for position, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and position != len(text) - 1:
                return False  # the opening bracket closed before the end
    return depth == 0


def explicit(text: str) -> bool:
    """A message that marks itself as out of character."""
    return bool(_MARKED.match(text)) or enclosed(text)


def after(text: str, marker: str) -> str | None:
    """What follows a marker at the start of a message, or None if the message does not start with it."""
    marker = (marker or "").strip()
    stripped = text.lstrip()
    if not marker or not stripped.startswith(marker):
        return None
    return stripped[len(marker):].strip()


def signs_of_roleplay(text: str, names: list[str]) -> bool:
    """An action in asterisks, quoted speech, or one of the scene's characters named."""
    return bool(_ACTION.search(text) or _SPEECH.search(text) or find_mentions(names, text))


def chat_like(text: str, names: list[str]) -> bool:
    """Whether a message reads as chat: it shows a sign of chat and none of roleplay.

    A message with no letters or digits at all (a lone emoji, "???") counts
    as showing a sign of chat.
    """
    if explicit(text):
        return True
    chatty = bool(_CHAT.search(text)) or not re.search(r"[^\W_]", text)
    return chatty and not signs_of_roleplay(text, names)


def in_chat_run(flags: list[bool], run: int) -> list[bool]:
    """For each message, whether it is part of `run` or more chat-like messages in a row.

    `flags` says, message by message in order, whether each is chat-like.
    A `run` of 0 turns this off.
    """
    result = [False] * len(flags)
    if run <= 0:
        return result
    start = 0
    while start < len(flags):
        if not flags[start]:
            start += 1
            continue
        end = start
        while end < len(flags) and flags[end]:
            end += 1
        if end - start >= run:
            result[start:end] = [True] * (end - start)
        start = end
    return result
