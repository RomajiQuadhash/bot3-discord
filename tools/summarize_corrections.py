"""Summarise what has had to be corrected: replies written again, and notes found wrong.

Run by hand, outside Discord, from the repository folder:

    .venv\\Scripts\\python tools\\summarize_corrections.py

That counts, and writes output/corrections-summary.md in the docs folder. It
needs no model and sends nothing anywhere.

Add --write and a model reads the records and says, in words, what keeps
going wrong. By default that is the bot's own model server on this machine,
so the bot must be running. A larger model does this better: point --url at
any chat-completions server you control or trust.

    ... --write
    ... --write --url http://192.168.1.50:8080 --model some-model
    ... --write --url https://api.deepseek.com --model deepseek-chat --send-outside

The records hold what people wrote on the server. Sending them to a machine
that is not yours has to be asked for with --send-outside, and --no-context
leaves other people's messages out of what is sent (the bot's own replies
still go). A key for the server is read from SUMMARY_API_KEY in .env or the
environment, never from the command line.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rp import summary  # noqa: E402
from settings import load_settings, resolve_path  # noqa: E402


def _key() -> str:
    if os.environ.get("SUMMARY_API_KEY"):
        return os.environ["SUMMARY_API_KEY"]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "SUMMARY_API_KEY":
                return value.strip().strip('"').strip("'")
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarise replies written again and notes found wrong.")
    parser.add_argument("--since", default="", help="only what happened on or after this date, as 2026-12-01")
    parser.add_argument("--write", action="store_true", help="have a model say in words what keeps going wrong")
    parser.add_argument("--url", default="", help="the model server to ask; the bot's own, on this machine, if left out")
    parser.add_argument("--model", default="", help="the model's name, where the server needs one")
    parser.add_argument("--send-outside", action="store_true", help="allow a server that is not on this machine or network")
    parser.add_argument("--no-context", action="store_true", help="leave other people's messages out of what the model is sent")
    parser.add_argument("--out", default="", help="where to write the summary; output/corrections-summary.md in the docs folder if left out")
    args = parser.parse_args(argv)

    settings = load_settings()
    docs = resolve_path(settings.paths.docs_dir)
    redos = summary.read_redos(docs, args.since)
    checks = summary.read_checks(docs, args.since)
    removed = summary.read_removed(docs)
    parts = [
        f"# What has had to be corrected\n\nWritten {time.strftime('%Y-%m-%d %H:%M')}"
        + (f", covering {args.since} onwards" if args.since else "")
        + ". Notes removed or reworded carry no date, so that section always covers everything.",
        summary.figures(redos, checks, removed),
    ]

    if args.write:
        url = args.url or f"http://127.0.0.1:{settings.llama.port}"
        if summary.refused(url):
            print("That service is not used for this project. Nothing was sent.")
            return 2
        if not summary.is_local(url) and not args.send_outside:
            print(f"{url} is not on this machine or network, and the records hold what people wrote on the server.\n"
                  "Add --send-outside to send them there, and --no-context to leave other people's messages out.")
            return 2
        key = _key()

        def put(instructions: str, text: str) -> str:
            return summary.ask(url, args.model, instructions, text, key)

        for title, items, instructions in (
            ("What was wrong with the replies that were replaced", summary.redo_items(redos, not args.no_context), summary.REDO_INSTRUCTIONS),
            ("What kinds of mistake the notes have", summary.note_items(checks, removed), summary.NOTE_INSTRUCTIONS),
        ):
            if not items:
                continue
            print(f"{title}: {len(items)} items")
            try:
                parts.append(f"## {title}\n\n-# As a model read it, from {len(items)} items. Check it against the records.\n\n"
                             + summary.written(items, instructions, put, say=print))
            except RuntimeError as exc:
                print(f"  {exc}")
                parts.append(f"## {title}\n\nNot written: the model server did not answer.")

    out = Path(args.out) if args.out else docs / "output" / "corrections-summary.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    print(f"{len(redos)} replies written again, {len(checks)} verdicts on notes, {len(removed)} notes removed or reworded.")
    print(f"Summary written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
