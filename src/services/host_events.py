"""Hear about the things Windows does to the bot from outside, in time to act.

Two of them leave the bot looking online in Discord when it is not:

- The bot's window is closed, or the user logs off or shuts the PC down.
  Windows gives a console program about five seconds and then ends it.
- The PC goes to sleep. Programs get about two seconds' notice, and are told
  again when it wakes.

`watch` arranges for a coroutine to run in each case, and waits for it for as
long as Windows allows. Ctrl+C is left alone: Python already turns it into a
clean stop. On other systems `watch` does nothing.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

CTRL_BREAK, CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN = 1, 2, 5, 6
PBT_APMSUSPEND, PBT_APMRESUMEAUTOMATIC = 0x4, 0x12
DEVICE_NOTIFY_CALLBACK = 2

STOP_SECONDS = 4.5  # Windows ends the program 5 seconds after its window is closed
SLEEP_SECONDS = 1.5  # and allows about 2 before the PC sleeps

# Windows calls back into these, so they must not be garbage-collected.
_keep: list = []


def _run(loop: asyncio.AbstractEventLoop, action: Callable[[], Awaitable], wait: float | None, what: str) -> None:
    """Run a coroutine on the bot's loop from one of Windows' own threads."""
    try:
        future = asyncio.run_coroutine_threadsafe(action(), loop)
        if wait is not None:
            future.result(timeout=wait)
    except Exception as e:  # nothing useful can be raised into Windows
        logger.warning(f"Could not finish {what} in time: {type(e).__name__}")


def watch(
    loop: asyncio.AbstractEventLoop,
    on_stop: Callable[[], Awaitable],
    on_sleep: Callable[[], Awaitable],
    on_wake: Callable[[], Awaitable],
) -> bool:
    """Call `on_stop` when the window is closed, `on_sleep` before the PC sleeps, `on_wake` after.

    Returns whether both kinds of notice were set up.
    """
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    def console_event(kind: int) -> bool:
        if kind not in (CTRL_BREAK, CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN):
            return False  # Ctrl+C: leave it to Python
        logger.info("The window is closing or the PC is shutting down: stopping cleanly")
        _run(loop, on_stop, STOP_SECONDS, "a clean stop")
        return True

    def power_event(context, kind: int, setting) -> int:
        if kind == PBT_APMSUSPEND:
            logger.info("The PC is going to sleep: showing as offline until it wakes")
            _run(loop, on_sleep, SLEEP_SECONDS, "going offline before sleep")
        elif kind == PBT_APMRESUMEAUTOMATIC:
            logger.info("The PC has woken")
            _run(loop, on_wake, None, "coming back online")
        return 0

    console_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    power_type = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p)

    class Subscription(ctypes.Structure):
        _fields_ = [("Callback", power_type), ("Context", ctypes.c_void_p)]

    console_handler = console_type(console_event)
    subscription = Subscription(power_type(power_event), None)
    handle = ctypes.c_void_p()
    _keep.extend([console_handler, subscription, handle])

    console_ok = bool(ctypes.windll.kernel32.SetConsoleCtrlHandler(console_handler, True))
    power_ok = ctypes.windll.powrprof.PowerRegisterSuspendResumeNotification(
        DEVICE_NOTIFY_CALLBACK, ctypes.byref(subscription), ctypes.byref(handle)
    ) == 0
    if not (console_ok and power_ok):
        logger.warning(f"Could not ask Windows for notice of: {'' if console_ok else 'window close '}{'' if power_ok else 'sleep'}")
    return console_ok and power_ok
