"""Turn "that answer is wrong" into changes to the notes behind the answer.

After /discuss, a moderator can say in plain words what was wrong. The notes
the answer was built from are known exactly, so the model is asked only which
of those to reword or remove, and what to add. A person sees the proposal and
approves it before anything is changed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from rp import content
from rp.cast import find_mentions, mention_position, same_name
from rp.collate import _content_words, clean_fact
from rp.discuss import Note

MAX_NOTES = 60  # how many notes one correction is weighed against
MAX_CHANGES = 6
MAX_TOKENS = 500
MAX_NOTE_CHARS = 300

INSTRUCTIONS = (
    "You maintain reference notes for a roleplay server. A reader asked a question and was given "
    "an answer built from the numbered notes below. The reader now says what is wrong. Work out "
    "the smallest set of changes that makes the notes agree with the reader.\n"
    "- For a note the correction contradicts, give its number with \"reword\" and the corrected "
    "sentence, or with \"remove\" if it is simply false or does not belong there. When part of a "
    "note is still true, reword it so that the true part is kept.\n"
    "- If the correction states a fact that no note covers, put it under \"add\", with the name it "
    "is about. Use only a name from the list offered.\n"
    "- Leave every other note alone. Most notes are not affected.\n"
    "- Each note is one plain sentence that names its subject. State only what the reader said; "
    "invent nothing. Different versions of a character, such as one with a prefix on the name, "
    "are different characters.\n"
    'Answer with JSON only: {"changes": [{"note": 2, "action": "reword", "text": "..."}], '
    '"add": [{"about": "Name", "text": "..."}]}'
)
SCHEMA = {
    "type": "object",
    "properties": {
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "note": {"type": "integer"},
                    "action": {"type": "string", "enum": ["reword", "remove"]},
                    "text": {"type": "string"},
                },
                "required": ["note", "action", "text"],
            },
        },
        "add": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"about": {"type": "string"}, "text": {"type": "string"}},
                "required": ["about", "text"],
            },
        },
    },
    "required": ["changes", "add"],
}


@dataclass
class Discussion:
    """What /discuss answered, kept so the notes behind it can be corrected."""

    question: str
    answer: str
    notes: list[Note]
    sources: list[str]


def remember(holder, user_id: int, discussion: Discussion) -> None:
    """Keep a person's last discussion on `holder` (the bot). Memory only: gone at a restart."""
    holder.__dict__.setdefault("discussions", {})[user_id] = discussion


def last(holder, user_id: int) -> Discussion | None:
    return holder.__dict__.get("discussions", {}).get(user_id)


def _sentence(text) -> str:
    """A note as the model wrote it, without the "[Name]" tag it sometimes copies from the list."""
    return clean_fact(re.sub(r"^\s*(\d+\.\s*)?\[[^\]]{1,60}\]\s*", "", str(text)))[:MAX_NOTE_CHARS]


def offered_names(discussion: Discussion, also: list[str] = ()) -> list[str]:
    """Where a new note may be filed: what the answer drew on, plus anyone the correction names."""
    names = []
    for source in [*discussion.sources, *also]:
        if source == "the setting":
            name = "world: general"
        elif source.startswith("world "):
            name = "world: " + source[len("world "):]
        else:
            name = source
        if name not in names:
            names.append(name)
    if "world: general" not in names:
        names.append("world: general")
    return names[:14]


def build_messages(discussion: Discussion, correction: str, offered: list[str]) -> list[dict[str, str]]:
    notes = discussion.notes[:MAX_NOTES]
    listed = "\n".join(f"{n}. [{note.source}] {content.plain(note.text)}" for n, note in enumerate(notes, 1))
    request = (
        f"Question that was asked: {discussion.question}\n\n"
        f"Answer that was given: {discussion.answer}\n\n"
        f"Notes the answer was built from:\n{listed or '(none: it came from descriptions, not from notes)'}\n\n"
        f"Names a new note may be filed under: {', '.join(offered)}\n\n"
        f"The reader's correction: {correction.strip()}"
    )
    return [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": request}]


def read_changes(data: dict, discussion: Discussion, offered: list[str]) -> tuple[list[dict], str]:
    """Check the model's proposal against the notes. Returns (changes, why there are none).

    Anything that does not point at a real note, repeats itself or names a
    place that was not offered is dropped rather than trusted.
    """
    notes = discussion.notes[:MAX_NOTES]
    changes: list[dict] = []
    touched: set[int] = set()
    moved: list[dict] = []
    characters = [n for n in offered if not n.lower().startswith("world:")]
    for item in data.get("changes") or []:
        if not isinstance(item, dict) or not isinstance(item.get("note"), int):
            continue
        number, action = item["note"], item.get("action")
        if not 1 <= number <= len(notes) or number in touched or action not in ("reword", "remove"):
            continue
        note = notes[number - 1]
        new = _sentence(item.get("text", ""))
        if action == "reword" and (len(_content_words(new)) < 2 or new == content.plain(note.text)):
            continue
        touched.add(number)
        moved_to = None
        if action == "reword" and note.source in characters and mention_position(note.source, new) < 0:
            # The corrected sentence no longer names the character whose sheet
            # this is. If it names another, it is a fact about them: take the
            # note off this sheet and file the sentence on theirs.
            others = [n for _, n in find_mentions([c for c in characters if c != note.source], new)]
            if others:
                moved_to, action = others[0], "remove"
        changes.append({
            "kind": action, "source": note.source, "file": note.file, "section": note.section,
            "old": note.text, "new": new if action == "reword" else "",
        })
        if moved_to:
            moved.append({"about": moved_to, "text": new})
    # A model that wants to change most of what it was shown has misunderstood.
    if len(changes) > max(3, len(notes) // 2):
        return [], "The model wanted to change most of the notes, which a single correction should not need."

    written = {c["new"] for c in changes if c["new"]}
    for item in [*moved, *(data.get("add") or [])]:
        if not isinstance(item, dict):
            continue
        about = " ".join(str(item.get("about", "")).split())
        where = next((n for n in offered if n.lower() == about.lower() or same_name(n, about)), None)
        new = _sentence(item.get("text", ""))
        if not where or len(_content_words(new)) < 2 or new in written:
            continue
        written.add(new)
        changes.append({"kind": "add", "source": where, "about": where, "new": new})
    if not changes:
        return [], "The model could not tell which note that changes."
    return changes[:MAX_CHANGES], ""


def preview(changes: list[dict], applied: bool = False) -> str:
    """The proposal, or what was done, as a Discord message."""
    def cut(text: str) -> str:
        return text if len(text) <= 240 else text[:237] + "..."

    lines = []
    for number, change in enumerate(changes, 1):
        lines.append(f"`{number}` **{change['source']}**: {change['kind']}")
        if change["kind"] != "add":
            lines.append(f"> ~~{cut(change['old'])}~~")
        if change["new"]:
            lines.append(f"> {cut(change['new'])}")
    head = (
        f"**Applied {len(changes)} change(s).** `/notes undo` reverses all of them at once. "
        "Ask again with `/discuss` to see the difference."
        if applied
        else "**Proposed changes to the notes.** Nothing is changed until you press Apply."
    )
    return (head + "\n" + "\n".join(lines))[:1950]
