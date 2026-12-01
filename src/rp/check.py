"""Checking the notes by sample.

There are too many notes for a person to read them all. Notes drawn at
random and judged one at a time say how good the rest are: the share found
wrong among those checked is an estimate of the share wrong on file, and
the more are checked, the closer the estimate.

Every note has the same chance of being drawn, which is what makes the
estimate fair. A note is shown once: a verdict on it is kept, and it is not
drawn again.
"""
from __future__ import annotations

import json
import math
import random
import time
from dataclasses import dataclass
from pathlib import Path

from rp import content
from rp import notes as notes_tools
from rp.collate import CANON_NOTES, OBSERVED, _bullets, parse_sheet
from rp.docs import DocsStore

# The notes the bot took itself. A person's own notes are not checked.
CHECKED = (CANON_NOTES, OBSERVED)
RIGHT, WRONG, MISFILED, INCOMPLETE, UNSURE = "right", "wrong", "misfiled", "incomplete", "unsure"
VERDICTS = (RIGHT, WRONG, MISFILED, INCOMPLETE, UNSURE)
FOLDERS = ("characters", "species", "worlds")


@dataclass(frozen=True)
class Note:
    file: str  # as in the source log: "characters/wren.md"
    title: str
    section: str
    text: str

    @property
    def key(self) -> tuple[str, str]:
        return self.file, content.plain(self.text)


def _log(docs: DocsStore) -> Path:
    return docs.root / "state" / "checks.jsonl"


def _files(docs: DocsStore, name: str = "") -> list[Path]:
    if name:
        path, _ = notes_tools.target_path(docs, name)
        return [path] if path.exists() else []
    paths = [path for folder in FOLDERS for path in sorted((docs.root / folder).glob("*.md"))]
    return paths + ([docs.root / "world.md"] if (docs.root / "world.md").exists() else [])


def pool(docs: DocsStore, name: str = "") -> list[Note]:
    """Every note the bot took that is on file now: on one sheet, or on all of them."""
    found = []
    for path in _files(docs, name):
        title, sections = parse_sheet(path.read_text(encoding="utf-8"))
        file = path.relative_to(docs.root).as_posix()
        found += [Note(file, title, section, text) for section in CHECKED for text in _bullets(sections.get(section, ""))]
    return found


def judged(docs: DocsStore) -> list[dict]:
    """Each verdict given in this round of checking, oldest first."""
    path = _log(docs)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def draw(docs: DocsStore, name: str = "", rng: random.Random | None = None, open_only: bool = False) -> Note | None:
    """A note chosen at random from those not judged yet, or None when there is none left.

    With `open_only`, a restricted note is never drawn: neither one marked
    so on its sheet, nor one the source log says was read from a restricted
    place. That is for a person who is not a moderator.
    """
    seen = {(entry["file"], entry["fact"]) for entry in judged(docs)}
    left = [note for note in pool(docs, name) if note.key not in seen]
    if not open_only:
        return (rng or random).choice(left) if left else None
    left = [note for note in left if not content.is_marked(note.text)]
    (rng or random).shuffle(left)
    return next((note for note in left if not (source_of(docs, note) or {}).get("restricted")), None)


def source_of(docs: DocsStore, note: Note) -> dict | None:
    """Where a note was taken from, as the source log has it: the latest reading that gave this note."""
    log = docs.root / "state" / "provenance.jsonl"
    if not log.exists():
        return None
    wanted, found = content.plain(note.text), None
    for line in log.read_text(encoding="utf-8").splitlines():
        # A cheap test first: the log has thousands of lines and one is wanted.
        if note.file in line:
            entry = json.loads(line)
            if entry.get("file") == note.file and content.plain(entry.get("fact", "")) == wanted:
                found = entry
    return found


def record(docs: DocsStore, note: Note, verdict: str, by: int | str = "", completed: str = "") -> str:
    """Keep a verdict on a note. Returns what was done.

    A note judged wrong is also removed, as /notes remove would. A note
    judged incomplete can come with `completed`, the note as the person
    filled it in: that takes its place, as /notes edit would.
    """
    if verdict not in VERDICTS:
        raise ValueError(verdict)
    entry = {"file": note.file, "section": note.section, "fact": content.plain(note.text), "verdict": verdict,
             "at": time.strftime("%Y-%m-%d %H:%M"), "by": str(by)}
    now = None
    if verdict == INCOMPLETE and completed.strip():
        now = notes_tools.reword_text(docs, note.file, note.section, note.text, completed)
        if now:
            entry["now"] = content.plain(now)
    with open(_log(docs), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if verdict == WRONG:
        gone = notes_tools.remove_text(docs, note.file, note.section, note.text, "found wrong in a check")
        return "Marked wrong and removed. `/notes undo` puts it back." if gone else "Marked wrong. It was no longer on the sheet."
    if verdict == INCOMPLETE and now:
        return "Marked incomplete, and completed in your words. `/notes undo` brings the earlier wording back."
    return {
        RIGHT: "Marked right.",
        INCOMPLETE: "Marked incomplete. It stays as it is; **Complete it** or `/notes edit` fills it in.",
        MISFILED: "Marked as true but on the wrong sheet. It stays where it is; `/notes move` puts it right.",
        UNSURE: "Left undecided. It does not count either way.",
    }[verdict]


def interval(bad: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """The range the true share very likely lies in, given `bad` of `total` checked (Wilson's, at 95%)."""
    if total == 0:
        return 0.0, 1.0
    share = bad / total
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    middle, scale = share + z * z / (2 * total), 1 + z * z / total
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)


def tally(docs: DocsStore) -> dict:
    """The verdicts so far, counted, with how many notes are on file."""
    counts = {verdict: 0 for verdict in VERDICTS}
    by_section = {section: [0, 0] for section in CHECKED}  # [not right, decided]
    for entry in judged(docs):
        verdict = entry["verdict"]
        counts[verdict] += 1
        if verdict != UNSURE and entry.get("section") in by_section:
            by_section[entry["section"]][1] += 1
            by_section[entry["section"]][0] += verdict != RIGHT
    decided = counts[RIGHT] + counts[WRONG] + counts[MISFILED] + counts[INCOMPLETE]
    return {"counts": counts, "decided": decided, "bad": decided - counts[RIGHT],
            "completed": sum(bool(entry.get("now")) for entry in judged(docs)),
            "by_section": by_section, "on_file": len(pool(docs))}


def _percent(share: float) -> str:
    return f"{round(100 * share)}%"


def report(docs: DocsStore) -> str:
    """What the checks so far say about all the notes, in plain words."""
    facts = tally(docs)
    counts, decided, bad, on_file = facts["counts"], facts["decided"], facts["bad"], facts["on_file"]
    if not decided:
        return (f"No notes have been checked yet. There are {on_file:,} on file that I took myself. "
                "`/notes check` shows you one at random.")
    low, high = interval(bad, decided)
    lines = [
        f"**Notes checked:** {decided} of the {on_file:,} I took that are on file now.",
        f"Right: {counts[RIGHT]}. Wrong: {counts[WRONG]}. True but on the wrong sheet: {counts[MISFILED]}. "
        f"Incomplete: {counts[INCOMPLETE]}" + (f" ({facts['completed']} completed)." if facts["completed"] else ".")
        + (f" Left undecided: {counts[UNSURE]}." if counts[UNSURE] else ""),
        f"**Estimate:** about {_percent(bad / decided)} of my notes have something wrong with them. With "
        f"{decided} checked, the true figure is very likely between {_percent(low)} and {_percent(high)}"
        + (f", which on {on_file:,} notes is roughly {round(low * on_file):,} to {round(high * on_file):,}." if on_file else "."),
    ]
    parts = [
        f"{label}: {wrong} of {checked} not right"
        for label, (wrong, checked) in (("from the descriptions", facts["by_section"][CANON_NOTES]),
                                        ("seen in roleplay", facts["by_section"][OBSERVED]))
        if checked
    ]
    if parts:
        lines.append("By where they came from: " + "; ".join(parts) + ".")
    if decided < 30:
        lines.append("-# Under 30 checked, so the range is wide. Around 50 gives a fair idea and 100 a good one.")
    return "\n".join(lines)


def start_over(docs: DocsStore) -> int:
    """Put the verdicts so far away and begin a new round, for after a rebuild or a change of model. Returns how many."""
    path = _log(docs)
    count = len(judged(docs))
    if path.exists():
        path.rename(path.with_name(f"checks-{time.strftime('%Y-%m-%d-%H%M%S')}.jsonl"))
    return count


def card(note: Note, source: dict | None, link: str = "") -> str:
    """One note, laid out for a person to judge, with where it came from."""
    where = {"characters": "the character", "species": "the species", "worlds": "the world"}.get(
        note.file.split("/")[0], "the general notes on the setting")
    kind = "from the descriptions" if note.section == CANON_NOTES else "seen in roleplay"
    lines = [f"On the sheet of {where} **{note.title}**, {kind}:", f"> {note.text}"]
    if source:
        place = f"#{source.get('source', '')}" + (f" in {source['world']}" if source.get("world") else "")
        lines.append(f"-# Taken from {place}" + (f". The messages it was read from start here: {link}" if link else "."))
    else:
        lines.append("-# I have no record of where this came from. It may have been reworded when notes were merged.")
    return "\n".join(lines)
