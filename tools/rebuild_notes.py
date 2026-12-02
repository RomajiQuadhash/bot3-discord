"""Ask the bot to rebuild its notes, or to take a sample of them, from the command line.

Run by hand, outside Discord, from the repository folder, while the bot is
running:

    .venv\\Scripts\\python tools\\rebuild_notes.py descriptions
    .venv\\Scripts\\python tools\\rebuild_notes.py everything
    .venv\\Scripts\\python tools\\rebuild_notes.py sample --where "some channel" --limit 200 --label trial

This does what /notes rebuild and /notes sample do, with one thing they
cannot: --url names a model server to take the notes for this one job, so a
larger model than the bot runs can do it without changing any setting.

    ... everything --url http://192.168.1.50:8080 --model some-model
    ... sample --label big --url https://gpu.example --model some-model --send-outside

The tool does not read Discord and does not talk to the model. It leaves a
request in the docs folder, and the bot, which is the one thing that reads
the server, picks it up within a few seconds and does the work. --wait stays
until it is done and prints the result; /status in Discord shows how far
along it is.

Taking notes means sending the model everything the bot reads. A server that
is not on this machine or network has to be asked for with --send-outside. A
key for it is read by the bot from NOTES_LLM_API_KEY in .env.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rp.summary import is_local, refused  # noqa: E402
from settings import load_settings, resolve_path  # noqa: E402

REQUEST = "tool-request.json"
WHAT = {
    "descriptions": "a rebuild of the notes from the description channels",
    "everything": "a full rebuild: the descriptions and the roleplay, which takes many hours on the local model",
    "sample": "a sample of notes into a side folder, leaving the real notes alone",
}


def main(argv: list[str] | None = None, pause=time.sleep) -> int:
    parser = argparse.ArgumentParser(description="Ask the running bot to rebuild its notes, or take a sample of them.")
    parser.add_argument("job", nargs="?", choices=list(WHAT), help="what to do")
    parser.add_argument("--where", default="", help="sample only: channels, forums or channel groups by name, with commas between")
    parser.add_argument("--limit", type=int, default=200, help="sample only: the most messages to read; 0 for no limit")
    parser.add_argument("--label", default="", help="sample only: the name of the folder under samples/")
    parser.add_argument("--url", default="", help="a model server to take the notes for this job; the bot's usual one if left out")
    parser.add_argument("--model", default="", help="the model's name, where the server needs one")
    parser.add_argument("--same-machine", action="store_true", help="the server at --url is on this PC, so replies and notes must take turns")
    parser.add_argument("--send-outside", action="store_true", help="allow a server that is not on this machine or network")
    parser.add_argument("--wait", action="store_true", help="stay until the job is done, and print how it went")
    parser.add_argument("--cancel", action="store_true", help="withdraw a request the bot has not started")
    parser.add_argument("--show", action="store_true", help="show the request on file and how it is going")
    args = parser.parse_args(argv)

    docs = resolve_path(load_settings().paths.docs_dir)
    path = docs / "state" / REQUEST
    on_file = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def line(request: dict) -> str:
        where = f", notes taken by {request.get('model') or 'the model'} at {request['url']}" if request.get("url") else ""
        return f"{request.get('job')}: {request.get('state')}{where}" + (f". {request['summary']}" if request.get("summary") else "")

    if args.show:
        print(line(on_file) if on_file else "No request is on file.")
        return 0
    if args.cancel:
        if not on_file or on_file.get("state") != "waiting":
            print("There is no waiting request to withdraw." + (" The one on file is " + on_file.get("state", "") + "." if on_file else ""))
            return 1
        path.unlink()
        print("Withdrawn.")
        return 0
    if not args.job:
        parser.print_help()
        return 1
    if on_file and on_file.get("state") in ("waiting", "running"):
        print(f"A request is already on file ({line(on_file)}). Wait for it, or withdraw it with --cancel if it has not started.")
        return 1
    if args.url:
        if refused(args.url):
            print("That service is not used for this project. Nothing was asked for.")
            return 2
        if not is_local(args.url) and not args.send_outside:
            print(f"{args.url} is not on this machine or network, and taking notes sends it everything the bot reads.\n"
                  "Add --send-outside to allow that for this job.")
            return 2

    request = {"job": args.job, "state": "waiting", "asked": time.strftime("%Y-%m-%d %H:%M")}
    if args.job == "sample":
        request.update(where=args.where, limit=max(0, args.limit), label=args.label)
    if args.url:
        request.update(url=args.url, model=args.model, same_machine=args.same_machine)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(request, indent=2), encoding="utf-8")
    print(f"Asked for {WHAT[args.job]}.")
    if args.url:
        print(f"For this job the notes are taken by {args.model or 'the model'} at {args.url}. No setting is changed.")
    print("The bot picks this up within a few seconds if it is running and not busy with another job. "
          "/status in Discord shows how far along it is.")
    if not args.wait:
        print("To see how it went: tools\\rebuild_notes.py --show")
        return 0

    seen, waited = "waiting", 0
    while True:
        pause(5)
        waited += 5
        now = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"state": "gone"}
        if now["state"] != seen:
            seen = now["state"]
            print(f"{time.strftime('%H:%M')} {seen}" + (f": {now['summary']}" if now.get("summary") else ""))
        if seen in ("done", "failed", "gone"):
            return 0 if seen == "done" else 1
        if seen == "waiting" and waited == 60:
            print("Not started after a minute. The bot may not be running, or is busy with another job. "
                  "The request stays on file; stop waiting with Ctrl+C, or withdraw it with --cancel.")


if __name__ == "__main__":
    raise SystemExit(main())
