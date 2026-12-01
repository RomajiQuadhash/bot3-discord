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

from rp import content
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
from rp.docs import DocsStore, add_alias, alias_key, read_aliases, slugify

NOTE_SECTIONS = (OWNER_NOTES, CANON_NOTES, OBSERVED)
WORLD_PREFIX = "world:"
SPECIES_PREFIX = "species:"


def target_path(docs: DocsStore, name: str) -> tuple[Path, str]:
    """The file a name refers to: a character sheet, or 'world: Name' for a world's notes."""
    name = " ".join(name.split())
    if name.lower().startswith(WORLD_PREFIX):
        world = name[len(WORLD_PREFIX):].strip()
        if not world or world.lower() in ("general", "setting"):
            return docs.root / "world.md", "World"
        return docs.root / "worlds" / f"{slugify(world)}.md", world
    if name.lower().startswith(SPECIES_PREFIX):
        name = name[len(SPECIES_PREFIX):].strip()
        return docs.root / "species" / f"{slugify(name)}.md", name
    # A plain name is a character's sheet, or a species' where there is no such character.
    return docs.sheet_path(name), name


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
    held_back = " ".join(sections.get(content.RESTRICTED_TEXT, "").split())
    if held_back:
        lines.append(f"Restricted description on file: {len(held_back)} characters, used only where restricted notes are allowed.")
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


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _key(docs: DocsStore, path: Path) -> str:
    return path.relative_to(docs.root).as_posix()


# --- numbers that stay put ----------------------------------------------------
# The numbers a person sees in /notes show are remembered. Later commands use
# that numbering, so removing note 3 does not turn note 4 into the new 3. The
# numbering is renewed each time the sheet is shown again.
def freeze(docs: DocsStore, viewer, name: str) -> list[tuple[str, str]]:
    """Remember the numbering this person is now looking at for this sheet."""
    path, _ = target_path(docs, name)
    view = numbered(path)
    store = docs.root / "state" / "note-views.json"
    views = _load(store, {})
    views[f"{viewer}:{_key(docs, path)}"] = view
    store.write_text(json.dumps(dict(list(views.items())[-60:]), ensure_ascii=False), encoding="utf-8")
    return view


def frozen(docs: DocsStore, viewer, name: str) -> list[tuple[str, str]]:
    """The numbering this person last saw for this sheet, or the current one if they have not looked."""
    path, _ = target_path(docs, name)
    view = _load(docs.root / "state" / "note-views.json", {}).get(f"{viewer}:{_key(docs, path)}")
    return [tuple(item) for item in view] if view is not None else freeze(docs, viewer, name)


def parse_numbers(text: str) -> list[int]:
    """'3', '3 5 8' or '3, 5, 8-10' as a sorted list of numbers."""
    numbers: set[int] = set()
    for part in re.split(r"[,;\s]+", text.strip()):
        if not part:
            continue
        match = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", part)
        if not match:
            raise ValueError(part)
        low, high = int(match[1]), int(match[2] or match[1])
        low, high = min(low, high), max(low, high)
        if high - low > 200:
            raise ValueError(part)
        numbers.update(range(low, high + 1))
    return sorted(numbers)


# --- small moves on one sheet -------------------------------------------------
def _take(path: Path, section: str, text: str) -> int | None:
    """Remove one note by its text. Returns where it was, or None if it is not there."""
    if not path.exists():
        return None
    title, sections = parse_sheet(path.read_text(encoding="utf-8"))
    notes = _bullets(sections.get(section, ""))
    if text not in notes:
        return None
    index = notes.index(text)
    notes.pop(index)
    sections[section] = "\n".join(f"- {n}" for n in notes)
    _write(path, title, sections)
    return index


def _put(path: Path, title: str, section: str, text: str, index: int | None = None) -> None:
    """Add one note to a section, at a position if given, unless it is already there."""
    existing_title, sections = parse_sheet(path.read_text(encoding="utf-8")) if path.exists() else ("", {})
    notes = _bullets(sections.get(section, ""))
    if text not in notes:
        notes.insert(len(notes) if index is None else min(index, len(notes)), text)
    sections[section] = "\n".join(f"- {n}" for n in notes)
    _write(path, existing_title or title, sections)


# --- the rejected list --------------------------------------------------------
# One line per removed note. The note-taker (rp.collate) reads this file and
# will not file a note that restates a rejected one in the same sheet.
def rejected_path(root: Path) -> Path:
    return root / "state" / "rejected.jsonl"


def _reject(docs: DocsStore, file: str, section: str, text: str, reason: str) -> None:
    with open(rejected_path(docs.root), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"file": file, "section": section, "fact": text, "reason": reason}, ensure_ascii=False) + "\n")


def _rejected_entries(docs: DocsStore) -> list[dict]:
    path = rejected_path(docs.root)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _unreject(docs: DocsStore, file: str, text: str) -> None:
    """Take a note back off the rejected list, so it may be filed again."""
    entries = _rejected_entries(docs)
    kept = [e for e in entries if not (e["file"] == file and e["fact"] == text)]
    rejected_path(docs.root).write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in kept), encoding="utf-8"
    )


# --- undo ---------------------------------------------------------------------
def _remember(docs: DocsStore, step: dict) -> None:
    store = docs.root / "state" / "undo.json"
    steps = _load(store, [])
    steps.append(step)
    store.write_text(json.dumps(steps[-30:], ensure_ascii=False), encoding="utf-8")


def undo(docs: DocsStore) -> str | None:
    """Reverse the most recent remove, move, edit, add or correction. Returns what was done, or None."""
    store = docs.root / "state" / "undo.json"
    steps = _load(store, [])
    if not steps:
        return None
    step = steps.pop()
    store.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
    if step["action"] == "batch":
        # Several changes made as one correction come back together, last first.
        for part in reversed(step["steps"]):
            _undo_step(docs, part)
        return f"Reversed a correction of {len(step['steps'])} note(s)."
    return _undo_step(docs, step)


def _undo_step(docs: DocsStore, step: dict) -> str:
    path = docs.root / step["file"]
    title = path.stem.replace("-", " ").title()
    action = step["action"]
    if action == "remove":
        # Each position was recorded after the removals before it, so the notes
        # go back last-removed first.
        for item in reversed(step["items"]):
            _put(path, title, item["section"], item["text"], item["index"])
            _unreject(docs, step["file"], item["text"])
        done = f"Put back {len(step['items'])} removed note(s)"
    elif action == "move":
        _take(docs.root / step["to_file"], OWNER_NOTES, step["text"])
        _put(path, title, step["section"], step["text"], step["index"])
        _unreject(docs, step["file"], step["text"])
        done = "Moved the note back"
    elif action == "edit":
        if step["section"] == OWNER_NOTES:
            index = _take(path, OWNER_NOTES, step["new"])
            _put(path, title, OWNER_NOTES, step["old"], index)
        else:
            _take(path, OWNER_NOTES, step["new"])
            _put(path, title, step["section"], step["old"], step["index"])
            _unreject(docs, step["file"], step["old"])
        done = "Restored the earlier wording"
    elif action == "restrict":
        for item in step["items"]:
            index = _take(path, item["section"], item["new"])
            if index is not None:
                _put(path, title, item["section"], item["old"], index)
        done = f"Put the restricted mark back as it was on {len(step['items'])} note(s)"
    else:  # add
        _take(path, OWNER_NOTES, step["text"])
        done = "Took the added note back out"
    _log(docs, "undo", file=step["file"], undone=action)
    return f"{done} on {step['file'].rsplit('/', 1)[-1].removesuffix('.md')}."


# --- corrections --------------------------------------------------------------
def remove_notes(
    docs: DocsStore, viewer, name: str, numbers: list[int], reason: str = ""
) -> tuple[list[tuple[int, str]], list[int]]:
    """Remove several notes by the numbers last shown. Returns (removed, numbers not found)."""
    path, _ = target_path(docs, name)
    view = frozen(docs, viewer, name)
    file = _key(docs, path)
    removed, missing, items = [], [], []
    for number in numbers:
        entry = view[number - 1] if 1 <= number <= len(view) else None
        index = _take(path, entry[0], entry[1]) if entry else None
        if index is None:
            missing.append(number)
            continue
        section, text = entry
        _reject(docs, file, section, text, reason)
        _log(docs, "remove", file=file, note=text, reason=reason)
        removed.append((number, text))
        items.append({"section": section, "text": text, "index": index})
    if items:
        _remember(docs, {"action": "remove", "file": file, "items": items})
    return removed, missing


def remove_text(docs: DocsStore, file: str, section: str, text: str, reason: str = "") -> bool:
    """Remove one note by its file and its words, as remove_notes does by number. False if it is not there."""
    index = _take(docs.root / file, section, text)
    if index is None:
        return False
    _reject(docs, file, section, text, reason)
    _log(docs, "remove", file=file, note=text, reason=reason)
    _remember(docs, {"action": "remove", "file": file, "items": [{"section": section, "text": text, "index": index}]})
    return True


def reword_text(docs: DocsStore, file: str, section: str, old: str, new: str) -> str | None:
    """Replace one of the bot's notes, found by its file and its words, with a person's wording.

    As edit_note does by number: the old wording is removed and remembered,
    so it does not return, and the new one is kept with the owner's notes.
    Returns the new wording, or None if nothing was changed.
    """
    path = docs.root / file
    # A restricted note that is reworded stays restricted.
    new = content.keep_mark(old, " ".join(new.split()))
    if not content.plain(new) or new == old or not path.exists():
        return None
    title = parse_sheet(path.read_text(encoding="utf-8"))[0]
    index = _take(path, section, old)
    if index is None:
        return None
    _reject(docs, file, section, old, f"reworded as: {new}")
    _put(path, title, OWNER_NOTES, new)
    _log(docs, "edit", file=file, old=old, new=new)
    _remember(docs, {"action": "edit", "file": file, "section": section, "old": old, "new": new, "index": index})
    return new


def restrict_notes(
    docs: DocsStore, viewer, name: str, numbers: list[int], restricted: bool = True
) -> tuple[list[tuple[int, str]], list[int]]:
    """Mark notes as restricted, or lift the mark, by the numbers last shown.

    Returns (changed, numbers not found or already as asked). The numbering
    the person is looking at stays valid afterwards.
    """
    path, title = target_path(docs, name)
    view = frozen(docs, viewer, name)
    file = _key(docs, path)
    changed, missing, items = [], [], []
    for number in numbers:
        entry = view[number - 1] if 1 <= number <= len(view) else None
        new = (content.mark(entry[1]) if restricted else content.plain(entry[1])) if entry else None
        index = _take(path, entry[0], entry[1]) if entry and new != entry[1] else None
        if index is None:
            missing.append(number)
            continue
        section, old = entry
        _put(path, title, section, new, index)
        _log(docs, "restrict" if restricted else "unrestrict", file=file, note=content.plain(old))
        changed.append((number, content.plain(old)))
        items.append({"section": section, "old": old, "new": new})
        view[number - 1] = (section, new)
    if items:
        _remember(docs, {"action": "restrict", "file": file, "items": items})
        store = docs.root / "state" / "note-views.json"
        views = _load(store, {})
        views[f"{viewer}:{file}"] = view
        store.write_text(json.dumps(views, ensure_ascii=False), encoding="utf-8")
    return changed, missing


def remove_note(docs: DocsStore, name: str, number: int, reason: str = "", viewer="") -> str | None:
    """Remove one note and remember it, so it is not filed there again."""
    removed, _ = remove_notes(docs, viewer, name, [number], reason)
    return removed[0][1] if removed else None


def move_note(docs: DocsStore, name: str, number: int, to: str, viewer="") -> str | None:
    """Move a note to another sheet, and remember it does not belong on this one."""
    path, _ = target_path(docs, name)
    view = frozen(docs, viewer, name)
    if not 1 <= number <= len(view):
        return None
    section, text = view[number - 1]
    index = _take(path, section, text)
    if index is None:
        return None
    file = _key(docs, path)
    _reject(docs, file, section, text, f"moved to {to}")
    # Where it lands is the owner's say-so, so it goes with the owner's notes:
    # a rebuild regenerates the bot's own sections but never touches those.
    target, title = target_path(docs, to)
    _put(target, title, OWNER_NOTES, text)
    _log(docs, "move", file=file, note=text, to=to)
    _remember(docs, {"action": "move", "file": file, "section": section, "text": text, "index": index,
                     "to_file": _key(docs, target)})
    return text


def edit_note(docs: DocsStore, name: str, number: int, text: str, viewer="") -> str | None:
    """Replace a note with a corrected wording. Returns the old wording.

    One of the owner's own notes is simply reworded. One of the bot's is
    removed and remembered, so its wording does not return, and the corrected
    version is kept with the owner's notes.
    """
    path, title = target_path(docs, name)
    view = frozen(docs, viewer, name)
    if not 1 <= number <= len(view):
        return None
    section, old = view[number - 1]
    # A restricted note that is reworded stays restricted.
    text = content.keep_mark(old, " ".join(text.split()))
    index = _take(path, section, old)
    if index is None:
        return None
    file = _key(docs, path)
    if section == OWNER_NOTES:
        _put(path, title, OWNER_NOTES, text, index)
    else:
        _reject(docs, file, section, old, f"reworded as: {text}")
        _put(path, title, OWNER_NOTES, text)
    _log(docs, "edit", file=file, old=old, new=text)
    _remember(docs, {"action": "edit", "file": file, "section": section, "old": old, "new": text, "index": index})
    return old


def add_note(docs: DocsStore, name: str, text: str) -> None:
    """Add a note in the owner's own words. These outrank everything the bot gathered."""
    path, title = target_path(docs, name)
    text = " ".join(text.split())
    _put(path, title, OWNER_NOTES, text)
    file = _key(docs, path)
    _log(docs, "add", file=file, note=text)
    _remember(docs, {"action": "add", "file": file, "text": text})


def apply_changes(docs: DocsStore, changes: list[dict], reason: str = "") -> list[dict]:
    """Apply several corrections found by text rather than by number. Returns those applied.

    Each change is {"kind": "reword" | "remove", "file", "section", "old", "new"}
    or {"kind": "add", "about", "new"}. A note that is no longer where it was
    is skipped. The whole lot is one step for undo.
    """
    done, steps = [], []
    for change in changes:
        if change["kind"] == "add":
            path, title = target_path(docs, change["about"])
            _put(path, title, OWNER_NOTES, change["new"])
            file = _key(docs, path)
            _log(docs, "add", file=file, note=change["new"])
            steps.append({"action": "add", "file": file, "text": change["new"]})
            done.append(change)
            continue
        path = docs.root / change["file"]
        file, section, old = change["file"], change["section"], change["old"]
        index = _take(path, section, old)
        if index is None:
            continue
        if change["kind"] == "remove":
            _reject(docs, file, section, old, reason)
            _log(docs, "remove", file=file, note=old, reason=reason)
            steps.append({"action": "remove", "file": file, "items": [{"section": section, "text": old, "index": index}]})
        else:
            new = content.keep_mark(old, change["new"])
            title = path.stem.replace("-", " ").title()
            if section == OWNER_NOTES:
                _put(path, title, OWNER_NOTES, new, index)
            else:
                # As with /notes edit: the bot's wording is kept from returning,
                # and the corrected one goes with the owner's notes.
                _reject(docs, file, section, old, f"reworded as: {new}")
                _put(path, title, OWNER_NOTES, new)
            _log(docs, "edit", file=file, old=old, new=new)
            steps.append({"action": "edit", "file": file, "section": section, "old": old, "new": new, "index": index})
        done.append(change)
    if steps:
        _remember(docs, {"action": "batch", "file": steps[0]["file"], "steps": steps})
    return done


# --- bringing back an earlier removal -----------------------------------------
def removed_from(docs: DocsStore, name: str) -> list[dict]:
    """Notes removed from a sheet, newest first, for choosing one to restore."""
    path, _ = target_path(docs, name)
    file = _key(docs, path)
    return [e for e in reversed(_rejected_entries(docs)) if e["file"] == file]


def restore(docs: DocsStore, name: str, number: int) -> str | None:
    """Put a removed note back where it came from and let it be filed again."""
    path, title = target_path(docs, name)
    entries = removed_from(docs, name)
    if not 1 <= number <= len(entries):
        return None
    entry = entries[number - 1]
    section = entry.get("section") or _section_before(docs, path, entry["fact"])
    _put(path, title, section, entry["fact"])
    _unreject(docs, entry["file"], entry["fact"])
    _log(docs, "restore", file=entry["file"], note=entry["fact"])
    return entry["fact"]


def _section_before(docs: DocsStore, path: Path, text: str) -> str:
    """Which section a note sat in, judged from the backups, for removals that did not record it."""
    backups = sorted((docs.root / "_superseded").glob(f"*/{path.parent.name}/{path.name}"), reverse=True)
    for backup in backups:
        _, sections = parse_sheet(backup.read_text(encoding="utf-8"))
        for section in NOTE_SECTIONS:
            if text in _bullets(sections.get(section, "")):
                return section
    return CANON_NOTES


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


# Words that come before a kind of thing and seldom before a person's name.
_BEFORE_A_KIND = (
    "an?|another|every|each|most|many|some|all|few|several|both|two|three|four|five|wild|young|adult|baby|fellow|other"
)


def likely_species(docs: DocsStore, least: int = 2) -> list[tuple[str, int]]:
    """Sheets whose name the notes use as a kind of thing: (name, how many notes do so).

    "A Marsh Hound", "most Marsh Hounds" and "Moss is a Marsh Hound" speak of
    a kind; nobody writes "an Ada" or "the Adas". Nothing is changed here:
    this only lists candidates for a person to judge.
    """
    marked = {alias_key(name) for name in docs.species()}
    files = [*(docs.root / "characters").glob("*.md"), *(docs.root / "species").glob("*.md"), *(docs.root / "worlds").glob("*.md"), docs.root / "world.md"]
    notes = [
        note for path in files if path.exists()
        for body in parse_sheet(path.read_text(encoding="utf-8"))[1].values() for note in _bullets(body)
    ]
    lowered = [note.lower() for note in notes]
    found = []
    for name in docs.character_names():
        if alias_key(name) in marked:
            continue
        key = r"\s+".join(re.escape(word) for word in name.split())
        uses = re.compile(
            rf"\b(?:{_BEFORE_A_KIND})\s+{key}\b(?!['\u2019])|\b{key}e?s\b(?!['\u2019])"
            rf"|\bis\s+(?:an?|the)\s+(?:[\w-]+\s+){{0,2}}{key}\b",
            re.IGNORECASE,
        )
        plain = name.lower()
        count = sum(1 for note, low in zip(notes, lowered) if plain in low and uses.search(note))
        if count >= least:
            found.append((name, count))
    return sorted(found, key=lambda pair: (-pair[1], pair[0]))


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
    source_title, theirs = parse_sheet(source_path.read_text(encoding="utf-8"))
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
    # It is kept as written, since the name is also shown to the model as one
    # the character answers to. Names merged into the old sheet earlier follow it.
    add_alias(docs.root, source_title or " ".join(source.split()), existing_title or title)
    _log(docs, "merge", source=source, into=into, notes=moved)
    return moved
