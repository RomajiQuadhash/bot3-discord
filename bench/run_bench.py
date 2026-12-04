"""Run fixed roleplay scenes through each candidate model and write one report.

The scenes in scenarios.json use made-up characters, so nothing private is
involved. Each reply is produced by the same prompt builder and length planner
the bot uses, with the same time budget, so results carry over.

Candidates are machine-specific and live in a gitignored TOML file:

    exe = "C:/path/to/llama-server.exe"

    [[model]]
    name = "my-model-q4"
    path = "C:/path/to/model.gguf"
    gpu_layers = "0"      # optional, default "auto"
    threads = 4           # optional
    ctx_size = 8192       # optional
    extra_args = []       # optional
    sampling = { temperature = 0.5 }   # optional, overrides [sampling]

Usage:
    python bench/run_bench.py [--candidates FILE] [--out FILE] [--only NAME ...]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

BENCH_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH_DIR.parent / "src"))

from rp.cast import decide, mention_position, same_character  # noqa: E402
from rp.length import plan_length, trim_to_sentence  # noqa: E402
from rp.prompt import (  # noqa: E402
    SceneMessage,
    build_messages,
    build_system_prompt,
    split_speaker,
    stop_sequences,
)
from rp.stream import CAST_IN_STREAM, Entry, note_for, place  # noqa: E402
from services.llama_server import LlamaServer, LlamaServerConfig, LlamaServerError  # noqa: E402
from services.llm import GenParams, LlamaCppBackend  # noqa: E402
from settings import load_settings  # noqa: E402


async def run_model(model: dict, exe: Path, data: dict, settings, out, layouts=("prefix",)) -> list[dict]:
    name = model["name"]
    ctx_size = model.get("ctx_size", settings.llama.ctx_size)
    cfg = LlamaServerConfig(
        exe=exe,
        model=Path(model["path"]),
        ctx_size=ctx_size,
        gpu_layers=str(model.get("gpu_layers", "auto")),
        threads=model.get("threads", settings.llama.threads),
        port=8179,
        extra_args=list(model.get("extra_args", [])),
        log_path=BENCH_DIR / "results" / "server.log",
    )
    out.write(f"\n# {name}\n\n")
    rows: list[dict] = []
    try:
        server = LlamaServer(cfg)
        await server.start()
    except LlamaServerError as exc:
        out.write(f"FAILED TO LOAD: {exc}\n")
        return rows

    backend = LlamaCppBackend(cfg.base_url, model=name)
    # A candidate may override sampling values, e.g. a lower temperature.
    sampling = SimpleNamespace(**{**vars(settings.sampling), **model.get("sampling", {})})
    try:
        # A warm-up with a few hundred prompt tokens teaches the pace tracker
        # this model's reading and writing speed, as the bot learns in use.
        warm = await backend.chat(
            [
                {"role": "system", "content": data["premise"] * 3},
                {"role": "user", "content": "Count from one to thirty in words."},
            ],
            GenParams(max_tokens=48, temperature=0.0),
        )
        out.write(
            f"Loaded in {server.load_seconds:.0f}s, gpu_layers={cfg.gpu_layers}, "
            f"threads={cfg.threads}, ctx={ctx_size}, warm-up: reads "
            f"{backend.pace.read_tps or 0:.0f} tok/s, writes {warm.tokens_per_second or 0:.1f} tok/s\n"
        )

        known = list(data["characters"])
        for sc in data["scenarios"]:
            for layout in layouts:
                history = [SceneMessage(a, t, a in known, n + 1) for n, (a, t) in enumerate(sc["history"])]
                partner_texts = [m.text for m in history if not m.is_bot]
                # Cast the scene exactly as the bot would: no one is told who to play.
                casting = decide(
                    history,
                    known,
                    respond="always",
                    sticky_messages=settings.rp.sticky_messages,
                    max_cast=settings.rp.max_cast,
                )
                limits = (settings.rp.sheet_chars, settings.rp.other_sheet_chars)
                cast = {
                    name: data["characters"][name][: limits[0] if i == 0 else limits[1]]
                    for i, name in enumerate(casting.cast)
                }
                system = build_system_prompt(cast, casting.players, data["premise"])
                scene, voices, label = history, None, name
                if layout == "stream":
                    # As the bot would have built the scene up: each character's notes
                    # in front of the first message they speak in or are named in.
                    def joined(who: str) -> int:
                        return next(
                            (m.id for m in history if m.author == who or mention_position(who, m.text) >= 0), history[-1].id
                        )

                    limit = settings.rp.stream_sheet_chars
                    entries = [Entry(n, joined(n), note_for(n, data["characters"][n][:limit])) for n in casting.cast]
                    system = build_system_prompt({}, casting.players, data["premise"], cast_note=CAST_IN_STREAM)
                    scene, voices, label = place(history, entries), casting.cast, f"{name} [notes in the scene]"
                draft = build_messages(
                    system, scene, plan_length(sc["length"], partner_texts), casting.lead, ctx_size, voices
                )
                budget = backend.pace.budget_tokens(draft, settings.llm.max_seconds)
                if budget is not None:
                    budget = max(budget, settings.rp.min_reply_tokens)
                plan = plan_length(sc["length"], partner_texts, budget)
                messages = build_messages(system, scene, plan, casting.lead, ctx_size, voices)
                result = await backend.chat(
                    messages,
                    GenParams(
                        max_tokens=plan.max_tokens,
                        temperature=sampling.temperature,
                        top_p=sampling.top_p,
                        min_p=sampling.min_p,
                        repeat_penalty=sampling.repeat_penalty,
                        stop=stop_sequences(casting.players, casting.cast, casting.lead),
                        seed=1234,
                    ),
                )
                speaker, text = split_speaker(result.text, casting.cast, casting.lead)
                expected = sc["expect_speaker"]
                if result.truncated:
                    text = trim_to_sentence(text)
                words = len(text.split())
                rows.append(
                    {
                        "model": label,
                        "scenario": sc["id"],
                        "seconds": result.seconds,
                        "tps": result.tokens_per_second or 0.0,
                        "words": words,
                        "target": plan.target_words,
                        "truncated": result.truncated,
                        "right_speaker": same_character(speaker, expected),
                    }
                )
                out.write(
                    f"\n## {label} / {sc['id']}\n\n"
                    f"- Tests: {sc['tests']}\n"
                    f"- Speaker: expected {expected}, cast step said "
                    f"`{casting.lead or 'model chooses'}` ({casting.reason}), reply came as **{speaker}**\n"
                    f"- Length: asked `{sc['length']}`, planned `{plan.mode}` (~{plan.target_words} words), "
                    f"got {words} words{' (hit token cap, trimmed)' if result.truncated else ''}\n"
                    f"- Time: {result.seconds:.1f}s total, {result.prompt_tokens} prompt tokens, "
                    f"{result.completion_tokens} generated at {result.tokens_per_second or 0:.1f} tok/s\n\n"
                    f"{text}\n"
                )
                out.flush()
    finally:
        await backend.aclose()
        await server.stop()
    return rows


def write_summary(rows: list[dict], max_seconds: float, out) -> None:
    out.write(
        "\n# Summary\n\n| Model | Scenes | Right speaker | Avg s | Worst s | Over budget "
        "| Avg tok/s | Avg words/target |\n|---|---|---|---|---|---|---|---|\n"
    )
    for name in dict.fromkeys(r["model"] for r in rows):
        mine = [r for r in rows if r["model"] == name]
        secs = [r["seconds"] for r in mine]
        ratio = sum(r["words"] / r["target"] for r in mine) / len(mine)
        out.write(
            f"| {name} | {len(mine)} | {sum(r['right_speaker'] for r in mine)}/{len(mine)} | "
            f"{sum(secs) / len(secs):.0f} | {max(secs):.0f} | "
            f"{sum(s > max_seconds for s in secs)} | {sum(r['tps'] for r in mine) / len(mine):.1f} | {ratio:.2f} |\n"
        )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--candidates", default=str(BENCH_DIR / "candidates.local.toml"))
    parser.add_argument("--scenarios", default=str(BENCH_DIR / "scenarios.json"))
    parser.add_argument("--out", default="")
    parser.add_argument("--only", nargs="*", help="run only the candidates with these names")
    parser.add_argument(
        "--sheets", choices=("prefix", "stream", "both"), default="",
        help="where the characters' notes go: the system prompt, the scene itself, or each scene both ways. "
             "Left out: as rp.sheets is set",
    )
    args = parser.parse_args()

    settings = load_settings()
    with open(args.candidates, "rb") as fh:
        candidates = tomllib.load(fh)
    data = json.loads(Path(args.scenarios).read_text(encoding="utf-8"))
    models = [m for m in candidates["model"] if not args.only or m["name"] in args.only]

    results_dir = BENCH_DIR / "results"
    results_dir.mkdir(exist_ok=True)
    out_path = Path(args.out) if args.out else results_dir / f"bench-{datetime.now():%Y%m%d-%H%M%S}.md"
    rows: list[dict] = []
    with open(out_path, "w", encoding="utf-8") as out:
        out.write(f"Benchmark run {datetime.now():%Y-%m-%d %H:%M}. Time budget {settings.llm.max_seconds}s per reply.\n")
        for model in models:
            print(f"running {model['name']} ...", flush=True)
            chosen = args.sheets or settings.rp.sheets
            layouts = ("prefix", "stream") if chosen == "both" else (chosen,)
            rows += await run_model(model, Path(candidates["exe"]), data, settings, out, layouts)
            out.flush()
        if rows:
            write_summary(rows, settings.llm.max_seconds, out)
    print(f"report: {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
