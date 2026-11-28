"""Corrections to the bot's notes made by a person, and the memory of them.

The bot's notes are plain Markdown and can be edited by hand, but a note
deleted by hand can come straight back the next time its source is read.
Changes made through these functions are remembered: a removed note goes on
a rejected list that the note-taker checks before filing anything.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from rp.cast import same_character, same_name
from rp.collate import (
    CANON_NOTES,
    OBSERVED,
    OWNER_NOTES,
    _bullets,
    base_name,
    match_sheet,
    merge_facts,
    parse_sheet,
    render_sheet,
)
from rp.docs import DocsStore, slugify

NOTE_SECTIONS = (OWNER_NOTES, CANON_NOTES, OBSERVED)
WORLD_PREFIX = "world:"


def target_path(docs: DocsStore, name: str) -> tuple[Path, str]:
    """The file a name refers to: a character sheet, or 'world: Name' for a world's notes."""
    name = " ".join(name.split())
    if name.lower().startswith(WORLD_PREFIX):
        world = name[len(WORLD_PREFIX):].strip()
        if not world or world.lower() in ("general", "setting"):
            return docs.root / "world.md", "World"
        return docs.root / "worlds" / f"{slugify(world)}.md", world
    return docs.root / "characters" / f"{slugify(name)}.md", name


def numbered(path: Path) -> list[tuple[str, str]]:
    """Every note in a file as (section, text), in the order they are numbered for people."""
    if not path.exists():
        return []
    _, sections = parse_sheet(path.read_text(encoding="utf-8"))
    return [(s, note) for s in NOTE_SECTIONS for note in _bullets(sections.get(s, ""))]


def describe(path: Path, limit: int = 3500) -> str:
    """A sheet's notes as numbered text, for showing to the person correcting them."""
    if not path.exists():
        return "There is no sheet by that name."
    title, sections = parse_sheet(path.read_text(encoding="utf-8"))
    lines = [f"**{title}**"]
    worlds = _bullets(sections.get("Worlds", ""))
    if worlds:
        lines.append("Worlds: " + ", ".join(worlds))
    description = " ".join(sections.get("Canon description", "").split())
    if description:
        lines.append(f"Description on file: {len(description)} characters, starting \"{description[:120]}...\"")
    number, current = 0, None
    for section, note in numbered(path):
        if section != current:
            lines.append(f"\n__{section}__")
            current = section
        number += 1
        lines.append(f"`{number}` {note}")
    if number == 0:
        lines.append("No notes on file.")
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit] + "\n... (cut short; the full sheet is in the docs folder)"


def _write(path: Path, title: str, sections: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_sheet(title, sections), encoding="utf-8")


def _log(docs: DocsStore, action: str, **details) -> None:
    with open(docs.root / "state" / "corrections.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M"), "action": action, **details}, ensure_ascii=False) + "\n")


# --- the rejected list --------------------------------------------------------
# One line per removed note. The note-taker (rp.collate) reads this file and
# will not file a note that restates a rejected one in the same sheet.
def rejected_path(root: Path) -> Path:
    return root / "state" / "rejected.jsonl"


# --- corrections --------------------------------------------------------------
def remove_note(docs: DocsStore, name: str, number: int, reason: str = "") -> str | None:
    """Remove note `number` and remember it, so it is not filed there again."""
    path, _ = target_path(docs, name)
    notes = numbered(path)
    if not 1 <= number <= len(notes):
        return None
    section, text = notes[number - 1]
    title, sections = parse_sheet(path.read_text(encoding="utf-8"))
    kept = [n for n in _bullets(sections.get(section, "")) if n != text]
    sections[section] = "\n".join(f"- {n}" for n in kept)
    _write(path, title, sections)
    file = path.relative_to(docs.root).as_posix()
    with open(rejected_path(docs.root), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"file": file, "fact": text, "reason": reason}, ensure_ascii=False) + "\n")
    _log(docs, "remove", file=file, note=text, reason=reason)
    return text


def move_note(docs: DocsStore, name: str, number: int, to: str) -> str | None:
    """Move note `number` to another sheet, and remember it does not belong on this one."""
    path, _ = target_path(docs, name)
    notes = numbered(path)
    if not 1 <= number <= len(notes):
        return None
    text = remove_note(docs, name, number, reason=f"moved to {to}")
    # Where it lands is the owner's say-so, so it goes with the owner's notes:
    # a rebuild regenerates the bot's own sections but never touches those.
    target, title = target_path(docs, to)
    existing_title, sections = parse_sheet(target.read_text(encoding="utf-8")) if target.exists() else ("", {})
    merged, _ = merge_facts(_bullets(sections.get(OWNER_NOTES, "")), [text])
    sections[OWNER_NOTES] = "\n".join(f"- {n}" for n in merged)
    _write(target, existing_title or title, sections)
    return text


def edit_note(docs: DocsStore, name: str, number: int, text: str) -> str | None:
    """Replace note `number` with a corrected wording. Returns the old wording.

    One of the owner's own notes is simply reworded. One of the bot's is
    removed and remembered, so its wording does not return, and the corrected
    version is kept with the owner's notes.
    """
    path, _ = target_path(docs, name)
    notes = numbered(path)
    if not 1 <= number <= len(notes):
        return None
    section, old = notes[number - 1]
    text = " ".join(text.split())
    if section == OWNER_NOTES:
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        reworded = [text if n == old else n for n in _bullets(sections.get(OWNER_NOTES, ""))]
        sections[OWNER_NOTES] = "\n".join(f"- {n}" for n in reworded)
        _write(path, title, sections)
        _log(docs, "edit", file=path.relative_to(docs.root).as_posix(), old=old, new=text)
    else:
        remove_note(docs, name, number, reason=f"reworded as: {text}")
        add_note(docs, name, text)
    return old


def add_note(docs: DocsStore, name: str, text: str) -> None:
    """Add a note in the owner's own words. These outrank everything the bot gathered."""
    path, title = target_path(docs, name)
    existing_title, sections = parse_sheet(path.read_text(encoding="utf-8")) if path.exists() else ("", {})
    notes = _bullets(sections.get(OWNER_NOTES, ""))
    text = " ".join(text.split())
    if text not in notes:
        notes.append(text)
    sections[OWNER_NOTES] = "\n".join(f"- {n}" for n in notes)
    _write(path, existing_title or title, sections)
    _log(docs, "add", file=path.relative_to(docs.root).as_posix(), note=text)


def find_duplicates(docs: DocsStore) -> list[tuple[str, str, str]]:
    """Pairs of sheets that look like one character: (keep, duplicate, why).

    Nothing is merged here; this only lists candidates for a person to judge.
    The sheet with more notes is suggested as the one to keep.
    """
    names = docs.character_names()
    size = {n: len(numbered(target_path(docs, n)[0])) for n in names}

    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if same_name(a, b):
                why = "same name apart from accents, case or punctuation"
            elif (base_name(a) != a or base_name(b) != b) and same_name(base_name(a), base_name(b)):
                why = "same name once a player tag is removed"
            elif same_character(a, b):
                why = "one is a shorter form of the other"
            else:
                continue
            keep, duplicate = (a, b) if size[a] >= size[b] else (b, a)
            pairs.append((keep, duplicate, why))
    return pairs


def merge_tagged(docs: DocsStore, players: set[str] = frozenset()) -> list[tuple[str, str]]:
    """Fold every sheet whose name carries a player tag into the untagged character.

    "Rook (pat)" goes into "Rook". If no untagged sheet exists yet, the tagged
    one becomes it. Returns the (tagged name, kept name) pairs.
    """
    merged = []
    for name in docs.character_names():
        plain = base_name(name, players)
        if plain == name or not plain:
            continue
        others = [n for n in docs.character_names() if n != name]
        keep = match_sheet(plain, others) or plain
        if merge_sheets(docs, name, keep) is not None:
            merged.append((name, keep))
    return merged


def merge_sheets(docs: DocsStore, source: str, into: str) -> int | None:
    """Fold one character's sheet into another's and set the emptied one aside."""
    source_path, _ = target_path(docs, source)
    target, title = target_path(docs, into)
    if not source_path.exists() or source_path == target:
        return None
    _, theirs = parse_sheet(source_path.read_text(encoding="utf-8"))
    existing_title, sections = parse_sheet(target.read_text(encoding="utf-8")) if target.exists() else ("", {})
    moved = 0
    for section, body in theirs.items():
        if _bullets(body):
            merged, added = merge_facts(_bullets(sections.get(section, "")), _bullets(body))
            sections[section] = "\n".join(f"- {n}" for n in merged)
            moved += added
        elif body.strip() and body.strip() not in sections.get(section, ""):
            sections[section] = (sections.get(section, "") + "\n\n" + body.strip()).strip()
    _write(target, existing_title or title, sections)
    aside = docs.root / "_superseded" / f"{time.strftime('%Y-%m-%d-%H%M')}-merged"
    aside.mkdir(parents=True, exist_ok=True)
    source_path.rename(aside / source_path.name)
    # Remember the merge, so the old name is filed under the kept sheet from now on.
    aliases_path = docs.root / "state" / "aliases.json"
    aliases = json.loads(aliases_path.read_text(encoding="utf-8")) if aliases_path.exists() else {}
    aliases[" ".join(source.split()).lower()] = existing_title or title
    aliases_path.write_text(json.dumps(aliases, indent=2, ensure_ascii=False), encoding="utf-8")
    _log(docs, "merge", source=source, into=into, notes=moved)
    return moved
