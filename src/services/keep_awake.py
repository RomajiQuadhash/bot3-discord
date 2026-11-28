"""Ask Windows not to put the PC to sleep for being idle while the bot runs.

A PC set to sleep after a spell of no keyboard or mouse will do so with the
bot running, and the bot is then offline until something wakes it. This
holds a request that the system stay up. It changes no power settings: the
request ends when the bot stops, and the screen may still turn off.

Windows ties the request to the thread that made it, so both calls must come
from the same long-lived thread. The bot makes them from its main thread.
On other systems these do nothing.
"""
from __future__ import annotations

import ctypes
import sys

ES_CONTINUOUS = 0x80000000  # keep the request until it is withdrawn
ES_SYSTEM_REQUIRED = 0x00000001  # the system must not sleep for being idle


def _set(flags: int) -> bool:
    if sys.platform != "win32":
        return False
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes, call.restype = [ctypes.c_uint], ctypes.c_uint
    # Returns the previous state, or 0 if the request was refused.
    return call(flags) != 0


def hold() -> bool:
    """Start keeping the PC awake. Returns whether the system accepted the request."""
    return _set(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)


def release() -> None:
    """Let the PC sleep when idle again."""
    _set(ES_CONTINUOUS)


def held() -> bool:
    """Whether this thread is currently keeping the PC awake."""
    if sys.platform != "win32":
        return False
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes, call.restype = [ctypes.c_uint], ctypes.c_uint
    # Setting a state returns the one before it: set "nothing extra" to read
    # the current state, then put it back.
    before = call(ES_CONTINUOUS)
    if before & ES_SYSTEM_REQUIRED:
        call(before)
    return bool(before & ES_SYSTEM_REQUIRED)
