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

from dataclasses import dataclass, field

from rp.cast import find_characters, find_mentions, fold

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


_OPENER = re.compile(r"\A\s*(\(\(|\[\[|//|ooc\b\s*[:,-]?)\s*", re.IGNORECASE)


def unwrap(text: str) -> str:
    """An out-of-character line without the marks that made it one."""
    text = text.strip()
    while enclosed(text):
        text = text[1:-1].strip()
    opened = _OPENER.match(text)
    if opened:
        text = text[opened.end():]
        if opened.group(1) in ("((", "[["):
            text = text.rstrip().rstrip(")]")
    return text.strip()


# --- instructions to the bot, given out of character --------------------------------
# What someone does with a character: plays, controls, voices, takes ...
_ACT = re.compile(
    r"\b(?:play(?:s|ing|ed)?|control\w*|voic(?:e|es|ing)|puppet\w*|speak(?:s|ing)? (?:as|for)|"
    r"writ(?:e|es|ing)(?: as| for)?|tak(?:e|es|ing)|handl(?:e|es|ing)|run(?:s|ning)?|be|have|use|rp(?:ing)?)\b"
)
_NEG = re.compile(
    r"\bnot\b|n't\b|\bnever\b|\bdont\b|\bstop\b|\bcannot\b|\bcant\b|\bshouldnt\b|\bwont\b|\bno longer\b|\bisnt\b"
)
# Ways of saying "keep away" that need no verb from _ACT.
_STRONG = re.compile(r"\bhands off\b|\bstay away from\b|\bbanned?\b|\boff[- ]limits\b|\bleave\b.{1,40}\balone\b|\bavoid\b")
_MINE = re.compile(
    r"\bmine\b|\bdibs\b|\bby me\b|\bmy character\b|\bleave\b.*\bto me\b|"
    r"\blet me (?:play|handle|take|control|voice|run|have|be)\b"
)
_I = re.compile(r"\b(?:i|i'm|im|i'll|i'd)\b")
_YOURS = re.compile(r"\ball yours\b|\byours\b|\bfree\b|\bup for grabs\b")
_ANYONE = re.compile(r"\b(?:anyone|everyone|anybody|everybody|whoever|all of them|them all)\b")
# A name the bot has no sheet for, after "play", "be", "as" and the like.
_NEW_NAME = re.compile(
    r"\b(?:[Pp]lay\w*|[Cc]ontrol\w*|[Vv]oic\w*|[Pp]uppet\w*|as|for|be|use|from|off)\s+([A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+){0,2})"
)

RESERVE, RELEASE = "reserve", "release"


@dataclass
class Directives:
    # (RESERVE or RELEASE, character). A release of "" means every character.
    changes: list = field(default_factory=list)
    # The bot was plainly told to keep away from someone, but not who.
    unclear: bool = False


def directives(
    text: str, names: list[str], also: dict[str, str] | None = None, addressed: bool = False, bot_names=(),
) -> Directives:
    """What an out-of-character line tells the bot about who may play whom.

    "The bot should not play Wren", "bot, hands off Wren", "I'm playing
    Wren" and "Wren is mine" keep Wren for the players. "The bot can play
    Wren" and "bot, Wren is yours" give her back. `names` are the characters
    on file plus any already kept for the players; a person claiming a
    character for themselves must name one of those, so that "I'm playing a
    game tonight" claims nothing. `addressed` says the line was aimed at the
    bot (it was mentioned, or this is a direct message), which lets "you"
    and a bare "don't play Wren" count as meant for it.

    This is pattern matching, not understanding. It is meant to catch the
    plain ways of saying it and to do nothing at all when unsure.
    """
    bots = "|".join(["bot", "ai", r"a\.i\.", *(re.escape(fold(n)) for n in bot_names if n)])
    the_bot = re.compile(rf"(?<![\w-])(?:{bots})(?![\w-])")
    result = Directives()
    for clause in re.split(r"[.!?;\n,]+|\bbut\b", text):
        low = fold(clause).replace("\u2019", "'")
        if not low.strip():
            continue
        if re.fullmatch(rf"\W*(?:hey|ok|okay|so|and|also|please)?\W*(?:the )?(?:{bots})\W*", low):
            addressed = True  # "Bot, ..." : what follows is said to it
            continue
        named = bool(the_bot.search(low))
        to_bot = named or (addressed and bool(
            re.search(r"\b(?:you|u|your|yours)\b", low)
            or re.match(r"\s*(?:please\s+)?(?:don'?t|do not|stop|never|hands off|avoid|leave)\b", low)
        ))
        act, negated = _ACT.search(low), _NEG.search(low)
        if _MINE.search(low) and not to_bot:
            kind, by_bot = RESERVE, False
        elif to_bot and (_STRONG.search(low) or (act and negated)):
            kind, by_bot = RESERVE, True
        elif _I.search(low) and act and not negated and not to_bot:
            kind, by_bot = RESERVE, False
        elif to_bot and (_YOURS.search(low) or act):
            kind, by_bot = RELEASE, True
        else:
            continue
        found = [name for _, name in find_characters(names, clause, also)]
        if not found and kind == RESERVE and by_bot:
            new = _NEW_NAME.search(clause)
            found = [new.group(1)] if new else []
        if not found and kind == RELEASE and _ANYONE.search(low):
            found = [""]
        if not found and kind == RESERVE and named:
            result.unclear = True
        for name in found:
            if (kind, name) not in result.changes:
                result.changes.append((kind, name))
    if result.changes:
        result.unclear = False
    return result


def mentions_bot(text: str, bot_names=()) -> bool:
    """Whether a line speaks of the bot, by any of the usual words or its own name."""
    bots = "|".join(["bot", "ai", r"a\.i\.", "narrator", *(re.escape(fold(n)) for n in bot_names if n)])
    return bool(re.search(rf"(?<![\w-])(?:{bots})(?![\w-])", fold(text)))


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
