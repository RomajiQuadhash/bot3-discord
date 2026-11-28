"""Ask the running bot to stop cleanly, and wait until it has taken the request.

Run by stop.bat. A clean stop closes the Discord connection properly, so the
bot shows as offline at once, and saves nothing new: progress is already
saved after every batch. Ending the process instead leaves it looking online
for a while.
"""
from __future__ import annotations

import sys
import time

from settings import load_settings, resolve_path

WAIT_SECONDS = 20


def main() -> int:
    request = resolve_path(load_settings().paths.docs_dir) / "state" / "stop-request"
    request.parent.mkdir(parents=True, exist_ok=True)
    request.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    # The bot looks for the request every two seconds and removes it when it acts.
    for _ in range(WAIT_SECONDS * 2):
        if not request.exists():
            print("The bot is stopping.")
            return 0
        time.sleep(0.5)
    request.unlink(missing_ok=True)
    print("No running bot picked up the request. It may not be running.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
