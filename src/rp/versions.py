"""The bot's version history: a number and release notes for each version.

Kept in state/versions.json in the docs folder, oldest first. The newest
entry is the current version. Version numbers are plain strings, so "1.2",
"2026-11" and "beta 3" are all fine.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from rp.docs import DocsStore

# A version's notes are shown in one Discord message, which holds 2000 characters.
MAX_NOTES = 1800
MAX_NUMBER = 40


def _path(docs: DocsStore) -> Path:
    return docs.root / "state" / "versions.json"


def _key(number: str) -> str:
    # "v1.2", "V1.2" and "1.2" are the same version.
    text = " ".join(number.split()).casefold()
    return text[1:] if text[:1] == "v" and text[1:2].isdigit() else text


def history(docs: DocsStore) -> list[dict]:
    """Every version on record, oldest first: {"version", "notes", "added"}, and for one recorded
    since commits were kept, {"at", "commit"}: the minute it was recorded and the code it was recorded on."""
    path = _path(docs)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def find(docs: DocsStore, number: str = "") -> dict | None:
    """One version's entry, or the current version when no number is given."""
    entries = history(docs)
    if not number.strip():
        return entries[-1] if entries else None
    return next((e for e in entries if _key(e["version"]) == _key(number)), None)


def add(docs: DocsStore, number: str, notes: str, commit: str = "") -> bool:
    """Record a version. Returns True if that number was already on record.

    A new number becomes the current version. A number already on record has
    its notes replaced and keeps its place, so correcting the notes of an old
    version does not make it the current one. `commit` is the code a new
    version is recorded on, so that what has changed since can be counted.
    """
    number = " ".join(number.split())
    notes = notes.strip()
    entries = history(docs)
    existing = next((e for e in entries if _key(e["version"]) == _key(number)), None)
    if existing:
        existing["notes"] = notes
    else:
        entry = {"version": number, "notes": notes, "added": time.strftime("%Y-%m-%d"), "at": time.strftime("%Y-%m-%d %H:%M")}
        entries.append({**entry, "commit": commit} if commit else entry)
    _path(docs).write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    return existing is not None


def unversioned(entry: dict | None, found) -> str:
    """What has been committed since the current version was recorded, for the owner. `found` is a gitlog.Since."""
    if entry is None:
        return "No version has been recorded yet, so there is nothing to count from. `/add-version` records one."
    when = entry.get("at") or entry["added"]
    on = f", on commit `{entry['commit'][:7]}`" if entry.get("commit") else ""
    lines = [f"**Current version: {entry['version']}**, recorded {when}{on}."]
    if not found.ok:
        return lines[0] + "\nI could not read the code's history: git did not answer from the folder I run in."
    if found.by_date:
        lines.append(
            "-# This version was recorded before I kept the commit with it, so I am counting from the start of "
            "that day: commits made that day before the note are counted too. The next version will be exact."
        )
    if not found.commits:
        return "\n".join([*lines, "Nothing has been committed since."])
    count = f"**{found.commits} commit{'s' if found.commits != 1 else ''} since.**"
    if found.pushed is None:
        count += " This branch has no upstream, so I cannot say how many are pushed."
    elif found.pushed >= found.commits:
        count += " All of them are pushed."
    else:
        count += f" {found.pushed} pushed, {found.commits - found.pushed} not yet pushed."
    lines.append(count)
    lines += [f"- {subject}" for subject in found.subjects]
    if found.commits > len(found.subjects):
        lines.append(f"-# and {found.commits - len(found.subjects)} earlier.")
    return "\n".join(lines)


def announcement(entry: dict) -> str:
    """A newly recorded version, as the message posted for everyone."""
    return f"**New version: {entry['version']}**\n{entry['notes']}".strip()


def describe(entry: dict, current: bool) -> str:
    """One version as a Discord message."""
    label = "Current version" if current else "Version"
    notes = entry["notes"] or "No release notes were recorded for this version."
    return f"**{label}: {entry['version']}** (added {entry['added']})\n{notes}"
