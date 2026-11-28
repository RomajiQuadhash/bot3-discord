"""Content levels: notes that are only to be used in some places.

A note can be marked restricted. The mark is part of the note's own line in
the sheet, so it travels with the note when it is moved, merged or reviewed,
and anyone reading the file can see it. A character's word-for-word
description from a restricted source is kept in a section of its own.

Where restricted material may be used is the server's choice: channels that
Discord marks age-restricted, threads, direct messages, or any mix of them,
plus a setting per channel that lifts or enforces the restriction there.
Everywhere else the restricted notes are left out of what the model is given.

This module decides nothing about what is restricted. That comes from the
channel rules, or from a person marking a note.
"""
from __future__ import annotations

MARK = "(restricted) "
RESTRICTED_TEXT = "Restricted description"

# Kinds of place a setting can name.
PLACES = ("age_restricted", "threads", "dms")
# A channel's own setting: follow the server's choice, always allow, never allow.
DEFAULT, OPEN, FILTERED = "", "open", "filtered"

GENERAL_AUDIENCE = (
    "- Keep this scene suitable for a general audience. Nothing sexually explicit and no graphic "
    "gore; when the story goes that way, imply it and move on."
)


def is_marked(note: str) -> bool:
    return note.startswith(MARK)


def mark(note: str) -> str:
    return note if is_marked(note) else MARK + note


def plain(note: str) -> str:
    """A note without its mark."""
    return note[len(MARK):] if is_marked(note) else note


def keep_mark(old: str, new: str) -> str:
    """A reworded note stays restricted if the wording it replaces was."""
    return mark(new) if is_marked(old) else new


def has_restricted(doc: str) -> bool:
    return f"\n- {MARK}" in "\n" + doc or f"\n## {RESTRICTED_TEXT}" in "\n" + doc


def visible(doc: str, allowed: bool) -> str:
    """A notes file as it may be used in one place.

    Where restricted material is allowed, the marks are dropped and the notes
    read like any others. Where it is not, the marked notes and the restricted
    description are left out entirely.
    """
    kept: list[str] = []
    skipping = False
    for line in doc.splitlines():
        if line.startswith("## "):
            held_back = line[3:].strip() == RESTRICTED_TEXT
            skipping = held_back and not allowed
            if held_back and allowed:
                # To the model this is simply more of the description.
                line = "## Further description"
        if skipping:
            continue
        if line.startswith("- " + MARK):
            if not allowed:
                continue
            line = "- " + line[2 + len(MARK):]
        kept.append(line)
    return "\n".join(kept)


def allowed_here(kinds: set[str], allow_in: list[str], override: str = DEFAULT) -> bool:
    """Whether restricted notes may be used in a place.

    `kinds` says what the place is (any of PLACES), `allow_in` is the server's
    setting, and `override` is the channel's own setting, which wins.
    """
    if override == OPEN:
        return True
    if override == FILTERED:
        return False
    return bool(kinds & set(allow_in))


def explain(kinds: set[str], allow_in: list[str], override: str = DEFAULT) -> str:
    """One phrase for /rp status saying what applies here and why."""
    if override == OPEN:
        return "restricted notes are used here (lifted for this channel)"
    if override == FILTERED:
        return "restricted notes are left out here (set for this channel)"
    names = {"age_restricted": "an age-restricted channel", "threads": "a thread", "dms": "a direct message"}
    hit = [names[k] for k in PLACES if k in kinds and k in allow_in]
    if hit:
        return f"restricted notes are used here (this is {hit[0]})"
    return "restricted notes are left out here"
