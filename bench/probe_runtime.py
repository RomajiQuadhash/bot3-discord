"""Measure raw speed of one llama-server configuration.

Starts the server with the given build, model and offload settings, evaluates
a prompt of roughly 700 tokens, generates a fixed number of tokens, and prints
one summary line. Use it to compare runtimes and offload settings before
judging output quality.

Example:
    python bench/probe_runtime.py --exe path/to/llama-server.exe \
        --model path/to/model.gguf --ngl auto --ctx 8192
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from services.llama_server import LlamaServer, LlamaServerConfig, LlamaServerError  # noqa: E402
from services.llm import GenParams, LlamaCppBackend  # noqa: E402

FILLER = (
    "The Lattice is a city grown inside a machine. Its districts are named for the "
    "processes that built them, and its citizens are echoes of people and stories the "
    "machine once observed from outside. "
)
LOG_PATTERNS = re.compile(r"offload|fit_params|device memory|MiB|n_gpu_layers", re.IGNORECASE)


async def _measure_lag(lags: list[float], interval: float = 0.05) -> None:
    """Record how late a normal-priority timer fires while the model is busy.

    This stands in for how sluggish the rest of the machine feels.
    """
    loop = asyncio.get_running_loop()
    while True:
        before = loop.time()
        await asyncio.sleep(interval)
        lags.append(max(loop.time() - before - interval, 0.0))


async def probe(args: argparse.Namespace) -> None:
    log_path = Path(tempfile.gettempdir()) / f"llama-probe-{args.port}.log"
    cfg = LlamaServerConfig(
        exe=Path(args.exe),
        model=Path(args.model),
        ctx_size=args.ctx,
        gpu_layers=args.ngl,
        threads=args.threads,
        port=args.port,
        extra_args=["-lv", "4", *args.extra],
        log_path=log_path,
        low_priority=not args.normal_priority,
    )
    priority = "normal" if args.normal_priority else "low"
    label = (
        f"{Path(args.exe).parent.name} | {Path(args.model).stem} | ngl={args.ngl} "
        f"ctx={args.ctx} t={args.threads} prio={priority} {' '.join(args.extra)}"
    )
    try:
        async with LlamaServer(cfg) as server:
            backend = LlamaCppBackend(cfg.base_url)
            messages = [
                {"role": "system", "content": FILLER * 18},
                {"role": "user", "content": "Describe a walk through the Lattice at dusk in rich detail."},
            ]
            lags: list[float] = []
            monitor = asyncio.create_task(_measure_lag(lags))
            result = await backend.chat(messages, GenParams(max_tokens=args.tokens))
            monitor.cancel()
            await backend.aclose()
            prompt_tps = result.prompt_tokens / result.prompt_seconds if result.prompt_seconds else 0
            lags.sort()
            p95 = lags[int(len(lags) * 0.95)] if lags else 0.0
            print(
                f"{label}\n  load {server.load_seconds:.1f}s | prompt {result.prompt_tokens} tok at "
                f"{prompt_tps:.0f} tok/s | gen {result.completion_tokens} tok at "
                f"{result.tokens_per_second:.2f} tok/s | total {result.seconds:.1f}s\n"
                f"  other-program lag while generating: p95 {p95 * 1000:.0f} ms, "
                f"worst {(lags[-1] if lags else 0) * 1000:.0f} ms"
            )
    except LlamaServerError as exc:
        print(f"{label}\n  FAILED: {exc}")
    if args.show_log and log_path.exists():
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if LOG_PATTERNS.search(line):
                print("    " + line[:200])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exe", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--ngl", default="auto", help="GPU layers: a number, 'auto' or 'all'")
    parser.add_argument("--ctx", type=int, default=8192)
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--normal-priority", action="store_true", help="do not lower llama-server's priority")
    parser.add_argument("--port", type=int, default=8178)
    parser.add_argument("--tokens", type=int, default=120)
    parser.add_argument("--show-log", action="store_true", help="print server log lines about memory and offload")
    parser.add_argument("extra", nargs="*", help="extra llama-server arguments, after --")
    asyncio.run(probe(parser.parse_args()))


if __name__ == "__main__":
    main()
