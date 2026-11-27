"""Assemble the chat messages sent to the model for one roleplay reply."""
from __future__ import annotations

import re
from dataclasses import dataclass

from rp.cast import NARRATOR, same_character
from rp.length import LengthPlan

Message = dict[str, str]

# Used only when the docs folder has no premise.md of its own.
DEFAULT_PREMISE = "A shared roleplay world. Details are given in the notes below."

NO_SHEET = (
    "Little is recorded about {name}. Build a personality from the name, the setting "
    "and how others treat them, and keep it consistent."
)

RULES = """\
- Every reply is one turn by one character. Begin with that character's name and a \
colon, like "Name: ...", then write only that character's speech, actions, thoughts \
and what they perceive.
- Decide who speaks from the scene itself: whoever was addressed, or whoever would \
naturally react. Someone not listed above may speak if the scene calls for them; \
build them from their name, the setting and how others treat them. Use \
"Narrator" only for pure description in which no character acts.
- Treat the notes above as true. Where they are silent, invent details that fit \
them, and stay consistent with what has already been established in this scene.
- When something strange is dropped into the scene, accept it and react in \
character. Do not question the premise or step out of the story.
- Match the scene's style: *actions in asterisks*, speech in quotes, the same tense \
and person the others are using.
- No preamble and no commentary about the roleplay itself."""


@dataclass(frozen=True)
class SceneMessage:
    author: str  # for the bot's own messages, the character it was voicing
    text: str
    is_bot: bool = False


def _estimate_tokens(text: str) -> int:
    return len(text) // 3 + 1


def build_system_prompt(
    cast: dict[str, str],
    players: list[str],
    premise: str = "",
    world_notes: str = "",
) -> str:
    """Everything that stays the same from turn to turn, so the server can cache it.

    `cast` maps each character the bot may voice in this scene to their sheet
    ('' when nothing is recorded).
    """
    parts = [
        "You are the roleplay partner on a Discord server. You give voice to the "
        "characters of this world that no player controls.",
        "## The setting\n" + (premise.strip() or DEFAULT_PREMISE),
    ]
    if world_notes.strip():
        parts.append("## World notes\n" + world_notes.strip())

    if cast:
        parts.append("## Characters you can voice")
        for name, sheet in cast.items():
            # A sheet's own '# Name' title would repeat the heading.
            body = re.sub(r"\A\s*# .*\n", "", sheet).strip()
            parts.append(f"### {name}\n{body or NO_SHEET.format(name=name)}")
    else:
        parts.append(
            "## Characters you can voice\nNo recorded character is in this scene yet. "
            "Voice whoever the scene calls for: an inhabitant who fits the setting, "
            f'or "{NARRATOR}" for description.'
        )

    if players:
        parts.append(
            "## Players' characters\n"
            + ", ".join(players)
            + " are played by people. Never write their speech, actions, thoughts or decisions."
        )
    parts.append("## How to play\n" + RULES)
    return "\n\n".join(parts)


def build_messages(
    system_prompt: str,
    history: list[SceneMessage],
    length: LengthPlan,
    lead: str = "",
    ctx_size: int = 8192,
) -> list[Message]:
    """Turn scene history into alternating chat turns that fit the context window."""
    budget = ctx_size - _estimate_tokens(system_prompt) - length.max_tokens - 200
    kept: list[SceneMessage] = []
    for msg in reversed(history):
        cost = _estimate_tokens(msg.text) + 8
        if kept and cost > budget:
            break
        budget -= cost
        kept.append(msg)
    kept.reverse()

    messages: list[Message] = [{"role": "system", "content": system_prompt}]
    for msg in kept:
        role = "assistant" if msg.is_bot else "user"
        content = f"{msg.author}: {msg.text}"
        # Many chat templates require strict user/assistant alternation.
        if messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})

    if len(messages) == 1 or messages[1]["role"] != "user":
        messages.insert(1, {"role": "user", "content": "[The scene is already under way.]"})
    if lead:
        note = f'[Next turn: {lead}. Begin with "{lead}:". {length.instruction}]'
    else:
        note = (
            "[Next turn: choose who responds. Begin with their name and a colon. "
            f"{length.instruction}]"
        )
    if messages[-1]["role"] == "user":
        messages[-1]["content"] += "\n\n" + note
    else:
        messages.append({"role": "user", "content": note})
    return messages


def stop_sequences(players: list[str], cast: list[str], lead: str = "") -> list[str]:
    """Stop when the model starts a second turn, for a player or another character."""
    others = [c for c in cast if not (lead and same_character(c, lead))] if lead else []
    names = list(dict.fromkeys([*players[-4:], *others]))
    return [f"\n{name}:" for name in names][:8]


_TAG = re.compile(r"\A\s*(?:\*\*|__)?\s*([^\n:*_\"]{1,40}?)\s*(?:\*\*|__)?\s*:\s*(?:\*\*|__)?[ \t]*")


def split_speaker(text: str, names: list[str], fallback: str) -> tuple[str, str]:
    """Separate the leading 'Name:' tag from a reply.

    The tag is trusted when it matches a known name, or at least looks like a
    name; otherwise the text is left whole and attributed to `fallback`.
    """
    match = _TAG.match(text)
    if match:
        tag = match.group(1).strip()
        known = next((n for n in names if same_character(tag, n)), None)
        looks_like_name = len(tag.split()) <= 4 and all(w[:1].isupper() for w in tag.split())
        if known or looks_like_name:
            return known or tag, text[match.end():].strip()
    return fallback or NARRATOR, text.strip()
