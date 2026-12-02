"""A summary of what has had to be corrected: replies written again, and notes found wrong.

The bot keeps three records of correction as it runs:

- output/rp_regenerated.md: each reply a person asked to have written again;
- state/checks.jsonl: each verdict given on a note in /notes check;
- state/rejected.jsonl: each note removed or reworded by a person.

This module reads them and says what they add up to. It is used by
tools/summarize_corrections.py, which is run by hand, outside Discord: the
counting needs no model, and the written part can be given to a larger model
than the one the bot runs, which is the point of doing it out here.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

_HEADER = re.compile(r"^## (\d{4}-\d\d-\d\d) \d\d:\d\d:\d\d \| (.*?) \| try (\d+) at this reply \| (.*)$", re.M)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
# The owner's standing rule for this project: this service is not used.
REFUSED_HOSTS = ("openai.com",)


@dataclass
class Redo:
    """One reply that was written again."""

    day: str
    speaker: str
    attempt: int
    where: str
    model: str = ""
    style: str = ""
    autoplay: bool = False
    changes: str = ""
    notes: list[str] = field(default_factory=list)
    before: str = ""
    replaced: str = ""
    instead: str = ""

    @property
    def speaker_changed(self) -> bool:
        return "the speaker changed" in self.changes


def _section(body: str, title: str, until: tuple[str, ...]) -> str:
    start = body.find(f"\n### {title}\n")
    if start < 0:
        return ""
    start += len(title) + 6
    ends = [body.find(f"\n### {other}\n", start) for other in until]
    ends = [end for end in ends if end >= 0]
    return body[start: min(ends) if ends else len(body)].strip()


def read_redos(root: Path, since: str = "") -> list[Redo]:
    """Every reply on record as written again, oldest first. `since` is a date: "2026-12-01"."""
    path = root / "output" / "rp_regenerated.md"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    heads = list(_HEADER.finditer(text))
    found = []
    for n, head in enumerate(heads):
        body = text[head.end(): heads[n + 1].start() if n + 1 < len(heads) else len(text)]
        day, speaker, attempt, where = head.groups()
        if since and day < since:
            continue
        redo = Redo(day, speaker, int(attempt), where.strip())
        for line in body.splitlines():
            if line.startswith("- Model: "):
                parts = [part.strip() for part in line[9:].split("|")]
                redo.model = parts[0]
                redo.style = next((part[7:] for part in parts if part.startswith("style: ")), "")
                redo.autoplay = any(part.startswith("autoplay") for part in parts)
            elif line.startswith("- Changes: "):
                redo.changes = line[11:]
            elif line.startswith("- Notes: "):
                redo.notes.append(line[9:])
            elif line.startswith("### "):
                break
        redo.before = _section(body, "Before it", ("Replaced",))
        redo.replaced = _section(body, "Replaced", ("Written instead",))
        redo.instead = _section(body, "Written instead", ())
        found.append(redo)
    return found


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_checks(root: Path, since: str = "") -> list[dict]:
    """Every verdict given in /notes check, every round of it, oldest first."""
    state = root / "state"
    files = [*sorted(state.glob("checks-*.jsonl")), state / "checks.jsonl"] if state.exists() else []
    return [entry for path in files for entry in _jsonl(path) if not since or entry.get("at", "")[:10] >= since]


def read_removed(root: Path) -> list[dict]:
    """Every note a person removed or reworded. These carry no date."""
    return _jsonl(root / "state" / "rejected.jsonl")


def _share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({round(100 * part / whole)}%)" if whole else "0"


def _top(counts: Counter, most: int = 8) -> str:
    return ", ".join(f"{name} ({count})" for name, count in counts.most_common(most)) or "none"


def _sheet(file: str) -> str:
    return file.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ")


def figures(redos: list[Redo], checks: list[dict], removed: list[dict]) -> str:
    """What the records add up to, counted. No model is involved, and nobody's words are quoted."""
    lines = ["## Replies written again", ""]
    if not redos:
        lines.append("None on record.")
    else:
        flagged = [redo for redo in redos if redo.notes]
        again = [redo for redo in redos if redo.attempt > 1]
        lines += [
            f"- {len(redos)} in all, between {redos[0].day} and {redos[-1].day}.",
            f"- Asked for more than once at the same reply: {_share(len(again), len(redos))}. "
            f"The most tries at one reply: {max(redo.attempt for redo in redos)}.",
            f"- The speaker changed on the new try: {_share(sum(redo.speaker_changed for redo in redos), len(redos))}.",
            f"- The notes on someone in the scene had changed around then, so the notes may have been at fault: "
            f"{_share(len(flagged), len(redos))}.",
            f"- By who was speaking: {_top(Counter(redo.speaker for redo in redos))}.",
            f"- By model: {_top(Counter(redo.model or 'unknown' for redo in redos))}.",
            f"- By play style: {_top(Counter(redo.style or 'unknown' for redo in redos))}.",
            f"- In autoplay: {_share(sum(redo.autoplay for redo in redos), len(redos))}.",
            f"- With their words on record (not someone's private scene): "
            f"{_share(sum(bool(redo.replaced) for redo in redos), len(redos))}.",
        ]
    lines += ["", "## Notes checked", ""]
    if not checks:
        lines.append("No verdicts on record.")
    else:
        verdicts = Counter(entry["verdict"] for entry in checks)
        decided = sum(count for verdict, count in verdicts.items() if verdict != "unsure")
        bad = decided - verdicts.get("right", 0)
        faulty = Counter(_sheet(entry["file"]) for entry in checks if entry["verdict"] not in ("right", "unsure"))
        by_section = Counter(entry.get("section", "") for entry in checks if entry["verdict"] not in ("right", "unsure"))
        lines += [
            f"- {decided} verdicts, and {verdicts.get('unsure', 0)} left undecided.",
            f"- Right: {verdicts.get('right', 0)}. Wrong: {verdicts.get('wrong', 0)}. On the wrong sheet: "
            f"{verdicts.get('misfiled', 0)}. Incomplete: {verdicts.get('incomplete', 0)}, of which "
            f"{sum(bool(entry.get('now')) for entry in checks)} were completed by hand.",
            f"- Not right: {_share(bad, decided)}.",
            f"- Sheets with the most notes found not right: {_top(faulty)}.",
            f"- Not right, by where the note came from: {_top(by_section)}.",
        ]
    lines += ["", "## Notes removed or reworded by a person", ""]
    if not removed:
        lines.append("None on record.")
    else:
        def kind(entry: dict) -> str:
            reason = entry.get("reason", "") or ""
            if reason.startswith("reworded as:"):
                return "reworded"
            return "removed in a check" if reason == "found wrong in a check" else "removed"
        lines += [
            f"- {len(removed)} in all: {_top(Counter(kind(entry) for entry in removed))}.",
            f"- Sheets with the most: {_top(Counter(_sheet(entry['file']) for entry in removed))}.",
        ]
    return "\n".join(lines)


# --- the written part, by a model --------------------------------------------------------------------
REDO_INSTRUCTIONS = (
    "You are reviewing a log from a roleplay bot on a chat server. Each item is a reply the bot wrote that a "
    "person asked it to write again: what came just before, the reply that was replaced, and the reply written "
    "instead. The replaced reply is the one somebody did not want. Say what was wrong with the replaced replies, "
    "as far as the comparison shows: recurring faults first, each with a rough count out of the items given, and "
    "a short example in a few words. Faults might be length, repetition, speaking for someone else's character, "
    "ignoring what was just said, the wrong tone, the wrong speaker, or facts that contradict the scene. Where an "
    "item says the notes may have been at fault, count it apart. Do not retell the scenes. Plain prose and short "
    "lists, under 300 words."
)
NOTE_INSTRUCTIONS = (
    "You are reviewing corrections made to the reference notes of a roleplay bot. Each item is a note a person "
    "judged wrong, incomplete or on the wrong sheet, or removed or reworded by hand; where it was reworded or "
    "completed, the person's wording follows. Say what kinds of mistake the note-taker makes: recurring kinds "
    "first, each with a rough count out of the items given and a short example in a few words. Kinds might be "
    "notes that leave out who or what, notes that state a guess as fact, a passing action kept as a lasting "
    "fact, notes about the wrong subject, or several facts run together. Plain prose and short lists, under "
    "300 words."
)
MERGE_INSTRUCTIONS = (
    "Below are findings from several batches of the same review. Combine them into one report: the most common "
    "problems first with rough totals, then anything that came up only once or twice, then at most five "
    "concrete suggestions for what to change. Do not repeat a point. Under 400 words."
)


def redo_items(redos: list[Redo], context: bool = True, each: int = 1200) -> list[str]:
    """The replies written again that have their words on record, each as one item for the model."""
    items = []
    for redo in redos:
        if not redo.replaced:
            continue
        parts = [f"[{redo.speaker}, try {redo.attempt}" + ("; the notes may have been at fault" if redo.notes else "")
                 + (f"; {redo.changes}" if redo.changes else "") + "]"]
        if context and redo.before:
            parts.append("Before it:\n" + redo.before[-each:])
        parts += ["Replaced:\n" + redo.replaced[:each], "Written instead:\n" + redo.instead[:each]]
        items.append("\n".join(parts))
    return items


def note_items(checks: list[dict], removed: list[dict]) -> list[str]:
    """The notes found at fault, each as one item for the model. A note is given once."""
    items, seen = [], set()
    for entry in checks:
        if entry["verdict"] in ("right", "unsure") or (entry["file"], entry["fact"]) in seen:
            continue
        seen.add((entry["file"], entry["fact"]))
        fixed = f"\nCompleted as: {entry['now']}" if entry.get("now") else ""
        items.append(f"[{entry['verdict']}; on the sheet of {_sheet(entry['file'])}]\n{entry['fact']}{fixed}")
    for entry in removed:
        fact = str(entry.get("fact", "")).removeprefix("(restricted) ")
        if (entry["file"], fact) in seen:
            continue
        seen.add((entry["file"], fact))
        reason = entry.get("reason", "") or ""
        fixed = f"\nReworded as: {reason[12:].strip()}" if reason.startswith("reworded as:") else ""
        why = "reworded" if fixed else ("removed" + (f": {reason}" if reason and reason != "found wrong in a check" else ""))
        items.append(f"[{why}; on the sheet of {_sheet(entry['file'])}]\n{fact}{fixed}")
    return items


def batches(items: list[str], chars: int = 9000) -> list[str]:
    """Items joined into pieces a model can read in one go."""
    made, now = [], ""
    for n, item in enumerate(items, 1):
        piece = f"Item {n}\n{item}\n\n"
        if now and len(now) + len(piece) > chars:
            made.append(now)
            now = ""
        now += piece
    return made + ([now] if now else [])


def is_local(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in LOCAL_HOSTS or host.startswith(("192.168.", "10.")) or host.endswith(".local")


def refused(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in REFUSED_HOSTS)


def ask(url: str, model: str, instructions: str, text: str, key: str = "", timeout: int = 900) -> str:
    """One question put to a chat-completions server. Raises RuntimeError with a plain reason if it fails."""
    payload = {"messages": [{"role": "system", "content": instructions}, {"role": "user", "content": text}],
               "temperature": 0.3, "max_tokens": 900}
    if model:
        payload["model"] = model
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
    request = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", json.dumps(payload).encode("utf-8"), headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
    except (urllib.error.URLError, OSError, KeyError, IndexError, ValueError) as exc:
        raise RuntimeError(f"The model server at {urlsplit(url).netloc} did not give an answer: {exc}") from exc


def written(items: list[str], instructions: str, put, chars: int = 9000, say=lambda text: None) -> str:
    """What a model makes of the items: each batch read on its own, then the findings combined.

    `put(instructions, text)` asks the model one question and returns its answer.
    """
    pieces = batches(items, chars)
    if not pieces:
        return ""
    findings = []
    for n, piece in enumerate(pieces, 1):
        say(f"  reading batch {n} of {len(pieces)}")
        findings.append(put(instructions, piece))
    if len(findings) == 1:
        return findings[0]
    say("  combining the findings")
    return put(MERGE_INSTRUCTIONS, "\n\n".join(f"Batch {n}\n{finding}" for n, finding in enumerate(findings, 1)))
