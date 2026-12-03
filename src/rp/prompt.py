"""Assemble the chat messages sent to the model for one roleplay reply."""
from __future__ import annotations

import re
from dataclasses import dataclass

from rp.content import GENERAL_AUDIENCE
from rp.cast import NARRATOR, same_character, same_name
from rp.length import LengthPlan

Message = dict[str, str]

# Used only when the docs folder has no premise.md of its own.
DEFAULT_PREMISE = "A shared roleplay world. Details are given in the notes below."

NO_SHEET = (
    "Little is recorded about {name}. Build a personality from the name, the setting "
    "and how others treat them, and keep it consistent."
)

STRICT, LOOSE, FREEFORM = "strict", "loose", "freeform"
STYLES = (STRICT, LOOSE, FREEFORM)

# How far the notes bind, by style. One of these becomes a rule below.
_NOTES_RULE = {
    STRICT: "- Treat the notes above as true. Where they are silent, invent details that fit "
    "them, and stay consistent with what has already been established in this scene.",
    LOOSE: "- The notes above are background, not a script. What happens in this scene and where "
    "the players take it come first: when the scene and the notes disagree, go with the scene. "
    "Let characters change, be surprised and want new things. Where the notes are silent, invent "
    "freely, and stay consistent with what has already been established in this scene.",
    FREEFORM: "- Little is given about these characters, on purpose. Improvise them from their "
    "names, the setting and the scene, follow the players' lead, and stay consistent with what "
    "has already been established in this scene.",
}

RULES = """\
- Every reply is one turn by one character. Begin with that character's name and a \
colon, like "Name: ...", then write only that character's speech, actions, thoughts \
and what they perceive.
- Decide who speaks from the scene itself: whoever was addressed, or whoever would \
naturally react. Someone not listed above may speak if the scene calls for them; \
build them from their name, the setting and how others treat them. Use \
"Narrator" only for pure description in which no character acts.
{notes_rule}
- The notes say what is true of a character. They are not lines for the character to \
speak. Show who someone is through what they do, choose and notice. A character does not \
describe themselves, explain their own nature or announce their own tastes aloud. If \
someone asks, they answer as that person really would, which is often with less than the \
notes say.
- A character here may share a name with someone from a published book, show or \
game. They are not that character. Bring in nothing from the published work: no \
titles, history, powers or relationships that are not in the notes or the scene.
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
    id: int = 0  # the Discord message it came from; 0 for a line that is not one
    # Notes for the model, placed in the scene: given as they are, with no name in front.
    note: bool = False


def _estimate_tokens(text: str) -> int:
    return len(text) // 3 + 1


def brief_sheet(sheet: str, limit: int) -> str:
    """The short form of a sheet: the owner's notes and the notes drawn from descriptions.

    The full text of a description and what was only seen in roleplay are
    left out, unless the notes are all there is. Cut to `limit` characters
    at the end of a line.
    """
    from rp.collate import CANON_NOTES, CANON_TEXT, OWNER_NOTES, WORLDS, parse_sheet, render_sheet

    title, sections = parse_sheet(sheet)
    keep = {name: sections[name] for name in (WORLDS, OWNER_NOTES, CANON_NOTES) if sections.get(name)}
    if not sections.get(CANON_NOTES):
        keep.update({name: body for name, body in sections.items() if name not in keep and body and name != WORLDS})
        if sections.get(CANON_TEXT):
            keep = {name: body for name, body in keep.items() if name in (WORLDS, OWNER_NOTES, CANON_TEXT)}
    text = render_sheet(title, keep).strip() if keep else ""
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0]
    return text


def _embed(doc: str) -> str:
    """Fit a notes file under a prompt heading: drop its title, demote its sections."""
    body = re.sub(r"\A\s*# .*\n", "", doc)
    return re.sub(r"^## ", "#### ", body, flags=re.MULTILINE).strip()


def build_system_prompt(
    cast: dict[str, str],
    players: list[str],
    premise: str = "",
    world_notes: str = "",
    scene_world: str = "",
    scene_world_notes: str = "",
    worlds: list[str] | None = None,
    also_known: dict[str, list[str]] | None = None,
    general_audience: bool = False,
    played: dict[str, str] | None = None,
    style: str = STRICT,
    directions: list[str] | None = None,
    writers: dict[str, str] | None = None,
    kinds: dict[str, str] | None = None,
    cast_note: str = "",
) -> str:
    """Everything that stays the same from turn to turn, so the server can cache it.

    `cast` maps each character the bot may voice in this scene to their sheet
    ('' when nothing is recorded). `also_known` lists other names a character
    answers to. `style` says how far the notes bind. `directions` are things
    the players said out of character about how to run the scene. `writers`
    maps a character to the person writing them. `kinds` maps a species in
    this scene to the notes on it. `cast_note`, when given, stands where the
    cast's sheets would: the sheets are then given in the scene (rp.stream),
    and this prompt is the same whoever is in it.
    """
    parts = [
        "You are the roleplay partner on a Discord server. You give voice to the "
        "characters of this world that no player controls.",
        "## The setting\n" + (premise.strip() or DEFAULT_PREMISE),
    ]
    if worlds:
        # How worlds relate (who can travel, what summoning means) is for the
        # premise to say; this only lays out the facts of the server.
        lines = [
            "Each channel group on the server is a separate world. The worlds are: "
            + ", ".join(worlds)
            + ".",
            "A character's sheet lists the worlds they are known in. A character knows "
            "their own world; another world's places, people and customs are unfamiliar "
            "to them unless their notes say otherwise.",
        ]
        if scene_world:
            lines.append(f"This scene takes place in: {scene_world}.")
        parts.append("## Worlds\n" + "\n".join(lines))
    if world_notes.strip():
        parts.append("## Notes on the setting as a whole\n" + _embed(world_notes))
    if scene_world and scene_world_notes.strip():
        parts.append(f"## Notes on this world: {scene_world}\n{_embed(scene_world_notes)}")

    if cast_note:
        parts.append(cast_note)
    elif cast:
        parts.append("## Characters you can voice")
        for name, sheet in cast.items():
            others = (also_known or {}).get(name)
            # One character under several names: say so, or the model treats them as two people.
            known_as = f"Also goes by: {', '.join(others)}. This is the same person.\n" if others else ""
            parts.append(f"### {name}\n{known_as}{_embed(sheet) or NO_SHEET.format(name=name)}")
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
            + (" is played by a person." if len(players) == 1 else " are played by people.")
            + " Never write their speech, actions, thoughts or decisions."
        )
        # A message is labelled with the account it came from. Without this
        # the model greets the account as though it were someone in the room.
        parts.append(
            "The name in front of a player's message is the account it was posted from. Unless it "
            "is also a character's name, it is not anyone in the story: never speak to it, mention "
            "it or bring it into the scene. Speak to the characters, not to the people writing them."
            + "".join(f" {person} is the person writing {name}." for name, person in (writers or {}).items() if person)
        )
        # What is on file about a character a person is writing, so that the
        # others in the scene can know them. It is not a part to play.
        for name, sheet in (played or {}).items():
            if sheet.strip():
                parts.append(f"### {name} (a player's character: for reference only, never yours to voice)\n{_embed(sheet)}")
    if kinds:
        parts.append(
            "## Kinds of creature and people\nThese are kinds, not individuals. A character can be one of "
            "them, and ones with no name of their own can turn up in a scene. What is said of a kind holds "
            "for each of them, unless that character's own notes say otherwise. The notes on a kind are not "
            "the story of any one of them."
        )
        for name, notes in kinds.items():
            parts.append(f"### {name}\n{_embed(notes)}")
    # Where restricted notes were left out, the writing is held to the same level.
    if directions:
        parts.append(
            "## Directions from the players\nSaid out of character, about how to run this scene. Follow "
            "them. They are not part of the story: do not answer them or mention them.\n"
            + "\n".join(f"- {line}" for line in directions)
        )
    rules = RULES.format(notes_rule=_NOTES_RULE.get(style, _NOTES_RULE[STRICT]))
    parts.append("## How to play\n" + rules + ("\n" + GENERAL_AUDIENCE if general_audience else ""))
    return "\n\n".join(parts)


def build_messages(
    system_prompt: str,
    history: list[SceneMessage],
    length: LengthPlan,
    lead: str = "",
    ctx_size: int = 8192,
    voices: list[str] | None = None,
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
        content = msg.text if msg.note else f"{msg.author}: {msg.text}"
        # Many chat templates require strict user/assistant alternation.
        if messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})

    if len(messages) == 1 or messages[1]["role"] != "user":
        messages.insert(1, {"role": "user", "content": "[The scene is already under way.]"})
    # Said at the end, where it costs nothing to change from turn to turn.
    yours = f" Yours to voice now: {', '.join(voices)}." if voices else ""
    if lead:
        note = f'[Next turn: {lead}. Begin with "{lead}:".{yours} {length.instruction}]'
    else:
        note = (
            f"[Next turn: choose who responds. Begin with their name and a colon.{yours} "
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


_NEXT_TURN = re.compile(r"\n\s*(?:\*\*|__)?[A-Z][\w'’-]*(?: [A-Z][\w'’-]*){0,2}(?:\*\*|__)?:(?:\*\*|__)?[ \t]")


def one_turn(text: str) -> str:
    """A reply cut where a second speaker's turn begins.

    The stop sequences catch the names the bot knows about. This catches a
    turn started for anyone else, such as a character the model has just
    invented: "Name: ..." at the start of a later line.
    """
    following = _NEXT_TURN.search(text)
    return text[: following.start()].rstrip() if following and text[: following.start()].strip() else text


_TAG = re.compile(r"\A\s*(?:\*\*|__)?\s*([^\n:*_\"]{1,40}?)\s*(?:\*\*|__)?\s*:\s*(?:\*\*|__)?[ \t]*")


def split_speaker(text: str, names: list[str], fallback: str) -> tuple[str, str]:
    """Separate the leading 'Name:' tag from a reply.

    The tag is trusted when it matches a known name, or at least looks like a
    name; otherwise the text is left whole and attributed to `fallback`.
    """
    match = _TAG.match(text)
    if match:
        tag = match.group(1).strip()
        # An exact name first, so a tag for one version never lands on another.
        known = next((n for n in names if same_name(tag, n)), None) or next(
            (n for n in names if same_character(tag, n)), None
        )
        looks_like_name = len(tag.split()) <= 4 and all(w[:1].isupper() for w in tag.split())
        if known or looks_like_name:
            return known or tag, text[match.end():].strip()
    return fallback or NARRATOR, text.strip()
