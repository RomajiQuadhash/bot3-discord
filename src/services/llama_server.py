"""Start and stop a local llama.cpp `llama-server` process."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

logger = logging.getLogger(__name__)


@dataclass
class LlamaServerConfig:
    exe: Path
    model: Path
    ctx_size: int = 8192
    gpu_layers: str = "auto"
    threads: int = 3
    port: int = 8177
    host: str = "127.0.0.1"
    extra_args: list[str] = field(default_factory=list)
    log_path: Path | None = None
    # Run below normal priority so the desktop (and Remote Desktop) stay
    # responsive while every allotted core is busy generating.
    low_priority: bool = True

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def command(self) -> list[str]:
        return [
            str(self.exe),
            "-m", str(self.model),
            "-c", str(self.ctx_size),
            "-ngl", str(self.gpu_layers),
            "-t", str(self.threads),
            "--host", self.host,
            "--port", str(self.port),
            # One slot, so the whole context window serves a single conversation.
            "-np", "1",
            *self.extra_args,
        ]


class LlamaServerError(RuntimeError):
    pass


def _kill_with_parent(proc: subprocess.Popen):
    """Windows: tie the child to a job object that kills it when this process dies.

    Without this, a bot that is killed or crashes leaves llama-server running
    with the whole model in memory, and a restart then loads a second copy.
    Returns the job handle, which must stay referenced; None if unavailable.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kill_on_job_close = 0x2000
    extended_limit_information = 9
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = kernel32.CreateJobObjectW(None, None)
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = kill_on_job_close
        ok = kernel32.SetInformationJobObject(
            job, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
        ) and kernel32.AssignProcessToJobObject(job, int(proc._handle))
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return job
    except OSError as exc:
        logger.warning("Could not tie llama-server to this process: %s", exc)
        return None


class LlamaServer:
    """Owns one llama-server child process. Use as an async context manager."""

    def __init__(self, config: LlamaServerConfig) -> None:
        self.config = config
        self._proc: subprocess.Popen | None = None
        self._job = None
        self._log = None
        self.load_seconds: float | None = None

    async def start(self, timeout: float = 900.0) -> float:
        cfg = self.config
        for path in (cfg.exe, cfg.model):
            if not path.exists():
                raise LlamaServerError(f"Not found: {path}")

        if cfg.log_path:
            cfg.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log = open(cfg.log_path, "w", encoding="utf-8", errors="replace")
        out = self._log or subprocess.DEVNULL

        logger.info("Starting llama-server: %s", " ".join(cfg.command()))
        started = time.monotonic()
        flags = 0
        if cfg.low_priority and sys.platform == "win32":
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS
        self._proc = subprocess.Popen(
            cfg.command(),
            cwd=cfg.exe.parent,
            stdout=out,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        self._job = _kill_with_parent(self._proc)

        async with aiohttp.ClientSession() as session:
            while True:
                if self._proc.poll() is not None:
                    code = self._proc.returncode
                    self._close_log()
                    raise LlamaServerError(
                        f"llama-server exited with code {code} while loading{self._log_tail()}"
                    )
                if time.monotonic() - started > timeout:
                    await self.stop()
                    raise LlamaServerError(f"llama-server not ready after {timeout:.0f}s")
                try:
                    async with session.get(
                        f"{cfg.base_url}/health", timeout=aiohttp.ClientTimeout(total=2)
                    ) as resp:
                        if resp.status == 200:
                            break
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(0.5)

        self.load_seconds = time.monotonic() - started
        logger.info("llama-server ready in %.1fs", self.load_seconds)
        return self.load_seconds

    async def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, 15)
            except subprocess.TimeoutExpired:
                proc.kill()
                await asyncio.to_thread(proc.wait)
        self._close_log()

    def _close_log(self) -> None:
        if self._log:
            self._log.close()
            self._log = None

    def _log_tail(self, lines: int = 15) -> str:
        path = self.config.log_path
        if not path or not path.exists():
            return ""
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n--- server log tail ---\n" + "\n".join(text[-lines:])

    async def __aenter__(self) -> "LlamaServer":
        await self.start()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stop()
