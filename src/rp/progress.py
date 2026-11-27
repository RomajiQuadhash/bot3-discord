"""Track a collation run: how much there is to read, how far it has got, and an ETA.

Everything recorded here is a count or a time. No message text, names or IDs
are written, so the files are safe to look at and to show.
"""
from __future__ import annotations

import html
import json
import time
from datetime import datetime
from pathlib import Path

KINDS = ("canon", "lore")
LABELS = {"canon": "Your descriptions (canon)", "lore": "Roleplay channels"}


def _blank() -> dict:
    return {"sources_total": 0, "sources_done": 0, "messages_total": 0, "messages_done": 0,
            "chars_total": 0, "chars_done": 0, "seconds": 0.0}


class Progress:
    def __init__(self, folder: Path, clock=time.time) -> None:
        self.json_path = folder / "state" / "progress.json"
        self.html_path = folder / "progress.html"
        self._clock = clock
        self._carry: dict | None = None
        self.data: dict = {}
        self._batch_started = 0.0

    # --- lifecycle ----------------------------------------------------------
    def begin_survey_quietly(self) -> None:
        """Start counting without touching the files (for routine checks)."""
        now = self._clock()
        # A read that was cut short by a restart carries on where it stopped,
        # so the count does not fall back to zero.
        self._carry = None
        if self.json_path.exists():
            try:
                previous = json.loads(self.json_path.read_text(encoding="utf-8"))
                if previous.get("state") == "reading":
                    self._carry = previous
            except (json.JSONDecodeError, OSError):
                pass
        self.data = {
            "state": "surveying", "started": now, "updated": now, "finished": None,
            "surveyed_sources": 0, "kinds": {k: _blank() for k in KINDS},
            "notes": {"characters": 0, "world": 0}, "sheets": 0, "worlds": 0,
            "paused_for_replies": 0, "eta_seconds": None,
        }

    def begin_survey(self) -> None:
        self.begin_survey_quietly()
        self.write()

    def surveyed(self, kind: str, messages: int, chars: int, show: bool = True) -> None:
        """One source has been looked at; `messages` is how many it has waiting."""
        self.data["surveyed_sources"] += 1
        if messages:
            entry = self.data["kinds"][kind]
            entry["sources_total"] += 1
            entry["messages_total"] += messages
            entry["chars_total"] += chars
        if show and self.data["surveyed_sources"] % 10 == 0:
            self.write()

    def begin_reading(self) -> None:
        if self._carry:
            for kind in KINDS:
                old, new = self._carry["kinds"][kind], self.data["kinds"][kind]
                for field in ("messages", "chars", "sources"):
                    new[f"{field}_done"] = old[f"{field}_done"]
                    new[f"{field}_total"] += old[f"{field}_done"]
                new["seconds"] = old["seconds"]
            for key in ("started", "notes", "sheets", "worlds", "paused_for_replies"):
                self.data[key] = self._carry[key]
        self.data["state"] = "reading"
        self._batch_started = self._clock()
        self._estimate()
        self.write()

    def batch_done(self, kind: str, messages: int, chars: int, added: dict[str, int],
                   sheets: int, worlds: int) -> None:
        now = self._clock()
        entry = self.data["kinds"][kind]
        entry["messages_done"] += messages
        entry["chars_done"] += chars
        entry["seconds"] += now - self._batch_started
        self._batch_started = now
        self.data["notes"]["characters"] += added.get("characters", 0)
        self.data["notes"]["world"] += added.get("world", 0)
        self.data["sheets"], self.data["worlds"] = sheets, worlds
        self._estimate()
        self.write()

    def source_done(self, kind: str) -> None:
        self.data["kinds"][kind]["sources_done"] += 1

    def paused(self) -> None:
        self.data["paused_for_replies"] += 1

    def finish(self) -> None:
        self.data["state"] = "done"
        self.data["finished"] = self._clock()
        self.data["eta_seconds"] = 0
        self.write()

    # --- estimate -----------------------------------------------------------
    def _estimate(self) -> None:
        """Seconds left, from the measured speed of each kind of source.

        Roleplay batches go faster than canon ones (fewer notes come out), so
        each kind uses its own speed once it has one; until then it borrows
        the speed of whatever has been measured.
        """
        kinds = self.data["kinds"]
        done_chars = sum(k["chars_done"] for k in kinds.values())
        done_seconds = sum(k["seconds"] for k in kinds.values())
        if done_chars < 2000 or done_seconds <= 0:
            self.data["eta_seconds"] = None
            return
        overall = done_chars / done_seconds
        remaining = 0.0
        for entry in kinds.values():
            speed = entry["chars_done"] / entry["seconds"] if entry["chars_done"] >= 2000 else overall
            remaining += (entry["chars_total"] - entry["chars_done"]) / speed
        self.data["eta_seconds"] = max(remaining, 0.0)

    # --- output -------------------------------------------------------------
    def write(self) -> None:
        self.data["updated"] = self._clock()
        self.json_path.parent.mkdir(parents=True, exist_ok=True)
        self.json_path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        self.html_path.write_text(render_html(self.data), encoding="utf-8")


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "working it out"
    minutes = int(seconds // 60)
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def _clock_time(stamp: float | None) -> str:
    return datetime.fromtimestamp(stamp).strftime("%H:%M") if stamp else "-"


def summary_line(data: dict) -> str:
    """One plain sentence describing where a run stands."""
    kinds = data["kinds"]
    total = sum(k["messages_total"] for k in kinds.values())
    done = sum(k["messages_done"] for k in kinds.values())
    if data["state"] == "surveying":
        return f"Counting what there is to read ({data['surveyed_sources']} channels and threads checked so far)."
    if data["state"] == "done":
        return f"Finished: read {done} messages at {_clock_time(data['finished'])}."
    eta = data["eta_seconds"]
    if eta is None:
        return f"Read {done} of {total} messages. Time left: not enough read yet to say."
    end = datetime.fromtimestamp(data["updated"] + eta)
    same_day = end.date() == datetime.fromtimestamp(data["updated"]).date()
    finish = end.strftime("%H:%M" if same_day else "%A %H:%M")
    return f"Read {done} of {total} messages. About {_duration(eta)} left (finishing around {finish})."


def render_html(data: dict) -> str:
    """A self-contained page that reloads itself, for watching a run locally."""
    kinds = data["kinds"]
    total = sum(k["chars_total"] for k in kinds.values())
    done = sum(k["chars_done"] for k in kinds.values())
    percent = 100 * done / total if total else (100 if data["state"] == "done" else 0)
    rows = []
    for kind in KINDS:
        entry = kinds[kind]
        part = 100 * entry["chars_done"] / entry["chars_total"] if entry["chars_total"] else 0
        rows.append(
            f"<tr><td>{html.escape(LABELS[kind])}</td>"
            f"<td class=num>{entry['sources_done']} / {entry['sources_total']}</td>"
            f"<td class=num>{entry['messages_done']} / {entry['messages_total']}</td>"
            f"<td><div class=bar><i style='width:{part:.1f}%'></i></div></td></tr>"
        )
    state = {"surveying": "Counting", "reading": "Reading", "done": "Finished"}[data["state"]]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>Bot reading progress</title>
<style>
:root {{ --bg:#f6f5f2; --fg:#1d1c1a; --muted:#6b6862; --card:#fff; --line:#e3e0da; --accent:#2f6f5e; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg:#161614; --fg:#ecebe7; --muted:#9d9a93; --card:#201f1d; --line:#33312e; --accent:#6fbfa8; }}
}}
body {{ margin:0; padding:24px 16px; background:var(--bg); color:var(--fg);
       font:16px/1.5 system-ui, "Segoe UI", sans-serif; }}
main {{ max-width:680px; margin:0 auto; }}
h1 {{ font-size:20px; margin:0 0 4px; }}
p.lead {{ margin:0 0 20px; color:var(--muted); }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; margin-bottom:16px; }}
.big {{ font-size:34px; font-weight:650; font-variant-numeric:tabular-nums; }}
.bar {{ height:10px; background:var(--line); border-radius:5px; overflow:hidden; min-width:90px; }}
.bar i {{ display:block; height:100%; background:var(--accent); }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); gap:12px; }}
.grid div span {{ display:block; color:var(--muted); font-size:13px; }}
.grid div b {{ font-size:20px; font-variant-numeric:tabular-nums; }}
table {{ width:100%; border-collapse:collapse; font-size:14px; }}
th, td {{ text-align:left; padding:8px 6px; border-top:1px solid var(--line); }}
th {{ color:var(--muted); font-weight:500; border-top:0; }}
.num {{ font-variant-numeric:tabular-nums; white-space:nowrap; }}
footer {{ color:var(--muted); font-size:13px; }}
</style></head><body><main>
<h1>Bot reading progress</h1>
<p class="lead">{html.escape(summary_line(data))}</p>
<div class="card">
  <div class="big">{percent:.0f}%</div>
  <div class="bar" style="margin:8px 0 14px"><i style="width:{percent:.1f}%"></i></div>
  <div class="grid">
    <div><span>Status</span><b>{state}</b></div>
    <div><span>Time left</span><b>{_duration(data['eta_seconds']) if data['state'] == 'reading' else '-'}</b></div>
    <div><span>Character sheets</span><b>{data['sheets']}</b></div>
    <div><span>Worlds with notes</span><b>{data['worlds']}</b></div>
    <div><span>Notes added this run</span><b>{data['notes']['characters'] + data['notes']['world']}</b></div>
    <div><span>Paused for replies</span><b>{data['paused_for_replies']}</b></div>
  </div>
</div>
<div class="card"><table>
<tr><th>Source</th><th>Channels and threads</th><th>Messages</th><th>Progress</th></tr>
{''.join(rows)}
</table></div>
<footer>Started {_clock_time(data['started'])} · updated {_clock_time(data['updated'])} ·
this page reloads every 30 seconds · counts only, no server content</footer>
</main></body></html>
"""
