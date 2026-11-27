"""Assemble the chat messages sent to the model for one roleplay reply."""
from __future__ import annotations

import re
from dataclasses import dataclass

from rp.length import LengthPlan

Message = dict[str, str]

# Used only when the docs folder has no premise.md of its own.
DEFAULT_PREMISE = "A shared roleplay world. Details are given in the notes below."

RULES = """\
- Write only as {name}: {name}'s speech, actions, thoughts and what {name} perceives.
- Never speak, act or decide for another player's character.
- Treat the notes above as true. Where they are silent, invent details that fit \
them, and stay consistent with what you have already established in this scene.
- When something strange is dropped into the scene, accept it and react as {name} \
would. Do not question the premise or step out of the story.
- Match the scene's style: *actions in asterisks*, speech in quotes, same tense \
and person the others are using.
- No preamble, no name prefix, no commentary about the roleplay itself."""


@dataclass(frozen=True)
class SceneMessage:
    author: str
    text: str
    is_bot: bool = False


def _estimate_tokens(text: str) -> int:
    return len(text) // 3 + 1


def build_system_prompt(
    character_name: str,
    character_sheet: str,
    premise: str = "",
    world_notes: str = "",
    other_characters: dict[str, str] | None = None,
) -> str:
    """Everything that stays the same from turn to turn, so the server can cache it."""
    parts = [
        f"You are a roleplay partner on a Discord server. In this scene you play {character_name}.",
        "## The setting\n" + (premise.strip() or DEFAULT_PREMISE),
    ]
    if world_notes.strip():
        parts.append("## World notes\n" + world_notes.strip())
    sheet = character_sheet.strip() or (
        f"Little is recorded about {character_name}. Build a personality from the name, "
        "the setting and how others treat them, and keep it consistent."
    )
    parts.append(f"## Your character: {character_name}\n{sheet}")
    for name, notes in (other_characters or {}).items():
        parts.append(f"## Also in this scene: {name}\n{notes.strip()}")
    parts.append("## How to play\n" + RULES.format(name=character_name))
    return "\n\n".join(parts)


def build_messages(
    system_prompt: str,
    character_name: str,
    history: list[SceneMessage],
    length: LengthPlan,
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
        content = msg.text if msg.is_bot else f"{msg.author}: {msg.text}"
        # Many chat templates require strict user/assistant alternation.
        if messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})

    if len(messages) == 1 or messages[1]["role"] != "user":
        messages.insert(1, {"role": "user", "content": "[The scene is already under way.]"})
    note = f"[Continue the scene as {character_name}. {length.instruction}]"
    if messages[-1]["role"] == "user":
        messages[-1]["content"] += "\n\n" + note
    else:
        messages.append({"role": "user", "content": note})
    return messages


def stop_sequences(history: list[SceneMessage]) -> list[str]:
    """Stop if the model starts writing a turn for one of the other players."""
    names = dict.fromkeys(m.author for m in history if not m.is_bot)
    return [f"\n{name}:" for name in list(names)[-4:]]


def clean_reply(text: str, character_name: str) -> str:
    """Strip a leading 'Name:' label, which models often add despite instructions."""
    return re.sub(rf"^\s*\**{re.escape(character_name)}\**\s*:\s*", "", text).strip()
