"""Decide from the scene alone whether the bot should speak, and as whom.

Nobody tells the bot which character to play. It reads the recent messages
and works it out: a character who is named gets to answer, a conversation the
bot is already in continues, and characters that people are playing are never
taken over. This step uses no model call, so it costs nothing on slow hardware;
when it cannot name a speaker, the model picks one from the cast it is given.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NARRATOR = "Narrator"

# Words too generic to identify a character on their own.
_TITLES = {
    "the", "of", "captain", "doctor", "dr", "mr", "mrs", "ms", "miss", "sir", "lady",
    "lord", "professor", "prof", "king", "queen", "prince", "princess", "agent", "master",
}


# Common ways roleplayers mark a message as out of character.
_OOC = re.compile(r"\s*(\(\(|\[\[|//|ooc\b)", re.IGNORECASE)


def _words(name: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", name.lower())


def same_character(a: str, b: str) -> bool:
    """True when two names plausibly refer to one character ('Vex' / 'Captain Vex')."""
    wa, wb = set(_words(a)), set(_words(b))
    if not wa or not wb:
        return False
    shared = (wa & wb) - _TITLES
    return bool(shared) and (wa <= wb or wb <= wa)


def mention_position(name: str, text: str) -> int:
    """Where a character is first named in a message, or -1 if they are not."""
    words = _words(name)
    keys = [" ".join(words)] + [w for w in words if len(w) >= 3 and w not in _TITLES]
    lowered = " ".join(_words(text))
    best = -1
    for key in keys:
        match = re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", lowered)
        if match and (best < 0 or match.start() < best):
            best = match.start()
    return best


@dataclass(frozen=True)
class Casting:
    reply: bool
    lead: str  # who should speak; "" leaves the choice to the model
    cast: list[str]  # characters the bot may voice in this scene, lead first
    players: list[str]  # names that people are playing here
    reason: str


def decide(
    history: list,
    known_characters: list[str],
    *,
    respond: str = "conversational",
    pinned: str = "",
    mentioned: bool = False,
    replied_to: str = "",
    sticky_messages: int = 2,
    max_cast: int = 4,
) -> Casting:
    """`history` is a list of rp.prompt.SceneMessage, oldest first.

    respond modes: "off" never replies; "addressed" replies when the bot is
    mentioned, replied to, or one of its characters is named; "conversational"
    also keeps an exchange going when the bot spoke within the last
    `sticky_messages` messages; "always" replies to everything.
    """
    players = list(dict.fromkeys(m.author for m in history if not m.is_bot))

    def free(name: str) -> bool:
        return not any(same_character(name, p) for p in players)

    def silent(reason: str) -> Casting:
        return Casting(False, "", [], players, reason)

    trigger = next((m for m in reversed(history) if not m.is_bot), None)
    if respond == "off" or trigger is None:
        return silent("replies are off" if respond == "off" else "nothing to answer")

    names = list(dict.fromkeys([*( [pinned] if pinned else [] ), *known_characters]))
    available = [n for n in names if free(n)]
    addressed = sorted(
        (pos, n) for n in available if (pos := mention_position(n, trigger.text)) >= 0
    )

    # Out-of-character asides are left alone unless the bot itself is mentioned.
    if _OOC.match(trigger.text) and not mentioned and respond != "always":
        return silent("out-of-character message")

    bot_turns = [i for i, m in enumerate(history) if m.is_bot]
    last_voice = history[bot_turns[-1]].author if bot_turns else ""
    since_bot = len(history) - 1 - bot_turns[-1] if bot_turns else None
    # An exchange continues only with the person the bot was answering, so a
    # bystander's remark right after the bot speaks does not draw a reply.
    partner = next(
        (m.author for m in reversed(history[: bot_turns[-1]]) if not m.is_bot), ""
    ) if bot_turns else ""
    conversing = (
        since_bot is not None
        and 1 <= since_bot <= sticky_messages
        and (not partner or trigger.author == partner)
    )

    if pinned:
        lead, reason = pinned, "pinned character"
    elif replied_to:
        lead, reason = replied_to, "reply to that character"
    elif addressed:
        lead, reason = addressed[0][1], "named in the message"
    elif last_voice and (conversing or mentioned):
        lead, reason = last_voice, "continuing the exchange"
    else:
        lead, reason = "", "model chooses the speaker"

    if respond == "always" or mentioned or replied_to or addressed:
        reply = True
    else:
        reply = respond == "conversational" and conversing
    if not reply:
        return silent("not addressed")

    # The cast: the lead, anyone else named just now, then characters already
    # part of the scene (voiced by the bot earlier, or named in recent messages).
    scene_text = " ".join(m.text for m in history if not m.is_bot)
    earlier_voices = [history[i].author for i in reversed(bot_turns)]
    in_scene = [n for n in available if mention_position(n, scene_text) >= 0]
    cast: list[str] = []
    for name in [lead, *(n for _, n in addressed), *earlier_voices, *in_scene]:
        if name and name != NARRATOR and free(name) and not any(same_character(name, c) for c in cast):
            cast.append(name)
    return Casting(True, lead, cast[:max_cast], players, reason)
