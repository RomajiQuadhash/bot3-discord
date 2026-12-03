"""What the bot is doing right now, in a few lines, for its owner.

Everything here is a count, a time or a label. No message text and no notes
are read, so the report is safe to look at anywhere.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

QUEUE_LABELS = {
    "rebuild_canon": "a rebuild from the description channels",
    "merge_tagged": "merging sheets whose names carried a player tag",
    "review_notes": "a review of its notes",
}
# How the job in hand is named while each queued job runs. A job stays in the
# queue file until it has finished, and should not be listed as still to come.
QUEUE_RUNNING = {"rebuild_canon": "Rebuilding", "merge_tagged": "Merging", "review_notes": "Reviewing"}
_LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\S+) (WARNING|ERROR|CRITICAL) (.*)$")
# Start-up lines from the Discord library about voice support, which the bot does not use.
_NOISE = ("PyNaCl", "davey")


def duration(seconds: float) -> str:
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def _count(number: int, word: str) -> str:
    return f"{number} {word}" + ("" if number == 1 else "s")


def queued(root: Path, running: str = "") -> list[str]:
    """Jobs waiting to run, in plain words, leaving out the one in hand (`running`)."""
    path = root / "state" / "after-scan.json"
    if not path.exists():
        return []
    try:
        queue = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return [
        QUEUE_LABELS.get(name, name)
        for name, wanted in queue.items()
        if wanted and not (running and running.startswith(QUEUE_RUNNING.get(name, "\0")))
    ]


def restricted_counts(root: Path) -> tuple[int, int]:
    """How many notes are marked restricted, and how many notes there are."""
    from rp.content import MARK

    marked = total = 0
    for path in [*(root / "characters").glob("*.md"), *(root / "species").glob("*.md"), *(root / "worlds").glob("*.md"), root / "world.md"]:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("- "):
                total += 1
                marked += line.startswith("- " + MARK)
    return marked, total


def replies_today(root: Path, now: float | None = None) -> tuple[int, str]:
    """How many replies were written today, and the time of the last one ('' if none)."""
    path = root / "output" / "rp_output.md"
    if not path.exists():
        return 0, ""
    today = datetime.fromtimestamp(now or time.time()).strftime("%Y-%m-%d")
    stamps = re.findall(rf"^## {today} (\d\d:\d\d):\d\d \| ", path.read_text(encoding="utf-8", errors="replace"), re.M)
    return len(stamps), (stamps[-1] if stamps else "")


def log_problems(root: Path, since: float) -> tuple[int, int, str]:
    """Warnings and errors logged since a time: (warnings, errors, the latest one)."""
    path = root / "logs" / "bot.log"
    if not path.exists():
        return 0, 0, ""
    started = datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M:%S")
    warnings = errors = 0
    latest = ""
    # The log is capped in size, so reading all of it is cheap.
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = _LOG_LINE.match(line)
        if not match or match[1] < started or any(word in match[4] for word in _NOISE):
            continue
        if match[3] == "WARNING":
            warnings += 1
        else:
            errors += 1
        latest = f"{match[1][11:16]} {match[4]}"
    return warnings, errors, latest


def render(facts: dict) -> str:
    """The status report as a Discord message.

    `facts` holds: now, started, model, write_tps, notes_model (only when
    another model takes the notes), keep_awake, replying,
    activity (job, detail, since) or None, queued, last_run_at, last_summary,
    next_check (seconds from now, or None), characters, species (how many,
    how many with notes), worlds, replies
    (count, last time), problems (warnings, errors, latest).
    """
    now = facts["now"]
    clock = datetime.fromtimestamp(now).strftime("%H:%M")
    speed = f"writing at {facts['write_tps']:.1f} tokens/s" if facts.get("write_tps") else "speed not measured yet"
    lines = [
        f"**Bot status** at {clock}",
        f"Running for {duration(now - facts['started'])}. Model: {facts['model']}, {speed}. "
        + (f"Notes are taken by {facts['notes_model']}, on a server of its own. " if facts.get("notes_model") else "")
        + ("Note taking is switched off for this run. " if facts.get("notes_off") else "")
        + f"Keeping the PC awake: {'yes' if facts['keep_awake'] else 'no'}.",
    ]

    activity = facts.get("activity")
    if activity:
        job, detail, since = activity
        doing = f"**Now:** {job}, for {duration(now - since)}."
        if detail:
            doing += f" {detail}"
    else:
        doing = "**Now:** idle."
    if facts.get("replying"):
        doing += " A reply is being written, which goes ahead of other work."
    lines.append(doing)

    if facts.get("queued"):
        when = "after this" if activity else "after the next check for new messages"
        lines.append(f"**Queued, to start {when}:** " + "; ".join(facts["queued"]) + ".")

    if facts.get("last_run_at"):
        last = f"**Last check for new messages:** {datetime.fromtimestamp(facts['last_run_at']).strftime('%H:%M')}. {facts['last_summary']}"
    else:
        last = "**Last check for new messages:** none since it started."
    if facts.get("next_check") is not None and not activity:
        last += f" Next in about {duration(facts['next_check'])}."
    lines.append(last)

    species = f"{facts['species'][0]} species ({facts['species'][1]} with notes), " if "species" in facts else ""
    lines.append(f"**On file:** {_count(facts['characters'], 'character')}, {species}{_count(facts['worlds'], 'world')}.")
    if "restricted" in facts:
        marked, total, here = facts["restricted"]
        lines.append(f"**Restricted notes:** {marked} of {total} notes are marked. {here[:1].upper()}{here[1:]}.")
    count, last_reply = facts["replies"]
    lines.append(f"**Replies today:** {count}" + (f", the last at {last_reply}." if count else "."))

    warnings, errors, latest = facts["problems"]
    if warnings or errors:
        lines.append(
            f"**In the log since it started:** {_count(errors, 'error')}, {_count(warnings, 'warning')}. "
            f"Latest: {latest[:300]}"
        )
    else:
        lines.append("**In the log since it started:** no warnings or errors.")
    return "\n".join(lines)[:1950]
