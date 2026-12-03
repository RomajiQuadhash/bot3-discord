"""Rebuilding the notes from the command line: the tool asks, and the bot does the work."""
import asyncio
import importlib.util
import json
import logging
from types import SimpleNamespace

import cogs.collation as collation_cog
from conftest import ROOT, run


def tool_for(docs, monkeypatch):
    spec = importlib.util.spec_from_file_location("rebuild_notes", ROOT / "tools" / "rebuild_notes.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "load_settings", lambda: SimpleNamespace(paths=SimpleNamespace(docs_dir=str(docs.root))))
    return tool


def request_on_file(docs):
    path = docs.root / "state" / "tool-request.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def test_the_tool_leaves_a_request_and_touches_nothing_else(docs, monkeypatch, capsys):
    tool = tool_for(docs, monkeypatch)
    assert tool.main([]) == 1 and request_on_file(docs) is None
    assert tool.main(["everything"]) == 0
    asked = request_on_file(docs)
    assert (asked["job"], asked["state"]) == ("everything", "waiting") and "url" not in asked
    assert "full rebuild" in capsys.readouterr().out

    # One at a time. A request the bot has not started can be withdrawn.
    assert tool.main(["descriptions"]) == 1 and request_on_file(docs)["job"] == "everything"
    assert tool.main(["--show"]) == 0 and "everything: waiting" in capsys.readouterr().out
    assert tool.main(["--cancel"]) == 0 and request_on_file(docs) is None
    assert tool.main(["--cancel"]) == 1

    assert tool.main(["sample", "--where", "harbour, bios", "--limit", "50", "--label", "Big Model"]) == 0
    asked = request_on_file(docs)
    assert (asked["where"], asked["limit"], asked["label"]) == ("harbour, bios", 50, "Big Model")
    (docs.root / "state" / "tool-request.json").write_text(json.dumps({**asked, "state": "running"}), encoding="utf-8")
    assert tool.main(["--cancel"]) == 1, "a job under way is not withdrawn from here"


def test_a_model_off_this_machine_has_to_be_asked_for(docs, monkeypatch, capsys):
    tool = tool_for(docs, monkeypatch)
    assert tool.main(["everything", "--url", "https://gpu.example.test", "--model", "big"]) == 2
    assert request_on_file(docs) is None and "--send-outside" in capsys.readouterr().out
    assert tool.main(["everything", "--url", "https://api.openai.com", "--send-outside"]) == 2 and request_on_file(docs) is None
    assert tool.main(["descriptions", "--url", "http://192.168.1.50:8080", "--model", "big", "--same-machine"]) == 0
    asked = request_on_file(docs)
    assert (asked["url"], asked["model"], asked["same_machine"]) == ("http://192.168.1.50:8080", "big", True)
    (docs.root / "state" / "tool-request.json").unlink()
    assert tool.main(["everything", "--url", "https://gpu.example.test", "--model", "big", "--send-outside"]) == 0
    assert request_on_file(docs)["url"] == "https://gpu.example.test" and "No setting is changed" in capsys.readouterr().out


def test_waiting_prints_how_it_went(docs, monkeypatch, capsys):
    tool = tool_for(docs, monkeypatch)
    path = docs.root / "state" / "tool-request.json"
    steps = iter(["running", "running", "done"])

    def pause(seconds):
        path.write_text(json.dumps({**request_on_file(docs), "state": next(steps), "summary": "Took 12 notes."}), encoding="utf-8")

    assert tool.main(["descriptions", "--wait"], pause=pause) == 0
    out = capsys.readouterr().out
    assert out.count(" running:") == 1 and "done: Took 12 notes." in out


def bot_side(docs):
    cog = collation_cog.Collation.__new__(collation_cog.Collation)
    cog.docs, cog.logger, cog._running = docs, logging.getLogger("test"), asyncio.Lock()
    usual = SimpleNamespace(model="the usual model")
    cog.bot = SimpleNamespace(llm=usual, notes_llm=usual, settings=SimpleNamespace(notes_llm=SimpleNamespace(same_machine=False, timeout_seconds=30)))
    cog.done, cog.told = [], []

    def job(name, summary):
        async def run_it():
            # What the job would find if it asked who takes the notes, and whether replies must wait for it.
            cog.done.append((name, cog._notes_llm().model, cog._notes_elsewhere()))
            return summary
        return run_it

    cog.rebuild_canon, cog.rebuild_everything = job("descriptions", "Rebuilt 3 sheets."), job("everything", "Rebuilt it all.")
    cog.sample = job("sample", "Took a sample.")

    async def tell(text):
        cog.told.append(text)

    cog._tell_owner = tell
    return cog


def test_the_bot_does_what_was_asked_and_says_how_it_went(docs):
    async def go():
        cog = bot_side(docs)
        path = docs.root / "state" / "tool-request.json"
        assert await cog.run_tool_request() == "", "nothing asked for"

        path.write_text(json.dumps({"job": "descriptions", "state": "waiting"}), encoding="utf-8")
        assert await cog.run_tool_request() == "Rebuilt 3 sheets."
        assert cog.done == [("descriptions", "the usual model", False)]
        after = request_on_file(docs)
        assert (after["state"], after["summary"]) == ("done", "Rebuilt 3 sheets.") and after["started"] and after["finished"]
        assert cog.told == ["The rebuild from the descriptions asked for from the command line has finished. Rebuilt 3 sheets."]
        assert await cog.run_tool_request() == "" and len(cog.done) == 1, "a finished request is not done twice"

        # A sample: the request is handed on as /notes sample would write it.
        path.write_text(json.dumps({"job": "sample", "state": "waiting", "where": "harbour", "limit": 50, "label": "Big Model"}), encoding="utf-8")
        assert await cog.run_tool_request() == "Took a sample."
        assert json.loads((docs.root / "state" / "sample.json").read_text(encoding="utf-8")) == {"where": "harbour", "limit": 50, "label": "big-model"}

        # Busy with something else: left waiting.
        path.write_text(json.dumps({"job": "everything", "state": "waiting"}), encoding="utf-8")
        async with cog._running:
            assert await cog.run_tool_request() == "" and request_on_file(docs)["state"] == "waiting"
        # Cut short by a restart, it is still marked as running, and is picked up again.
        path.write_text(json.dumps({"job": "everything", "state": "running", "started": "2026-12-01 09:00"}), encoding="utf-8")
        assert await cog.run_tool_request() == "Rebuilt it all." and request_on_file(docs)["started"] == "2026-12-01 09:00"
    run(go())


def test_a_model_named_for_the_job_is_used_for_it_and_put_away_after(docs):
    async def go():
        cog = bot_side(docs)
        path = docs.root / "state" / "tool-request.json"
        usual = cog.bot.notes_llm
        path.write_text(json.dumps({"job": "everything", "state": "waiting", "url": "http://192.168.1.50:8080", "model": "big"}), encoding="utf-8")
        await cog.run_tool_request()
        assert cog.done == [("everything", "big", True)], "another machine does the work, so replies need not wait"
        assert cog.bot.notes_llm is usual and cog._notes_llm() is usual and not cog._notes_elsewhere()

        path.write_text(json.dumps({"job": "descriptions", "state": "waiting", "url": "http://127.0.0.1:9000", "same_machine": True}), encoding="utf-8")
        await cog.run_tool_request()
        assert cog.done[-1] == ("descriptions", "its own model", False), "on this PC, notes and replies take turns"

        # A job that fails says so, and the usual model is back in place all the same.
        async def broken():
            raise RuntimeError("the server went away")

        cog.rebuild_canon = broken
        path.write_text(json.dumps({"job": "descriptions", "state": "waiting", "url": "http://192.168.1.50:8080"}), encoding="utf-8")
        try:
            await cog.run_tool_request()
        except RuntimeError:
            pass
        after = request_on_file(docs)
        assert after["state"] == "failed" and "the server went away" in after["summary"] and cog.bot.notes_llm is usual
    run(go())


# --- a run with note taking off --------------------------------------------------------------
def test_with_note_taking_off_nothing_is_read_and_no_job_starts(docs):
    async def go():
        cog = bot_side(docs)
        cog.cfg = SimpleNamespace(enabled=False, interval_minutes=30)
        assert cog.off
        path = docs.root / "state" / "tool-request.json"
        path.write_text(json.dumps({"job": "everything", "state": "waiting"}), encoding="utf-8")
        assert await cog.run_tool_request() == "" and cog.done == []
        assert request_on_file(docs)["state"] == "waiting", "it is still there for a run with note taking on"
        assert "switched off" in await cog.run() and await cog.apply_rule_changes() == ""
        await cog.cog_load()
        assert not cog.periodic.is_running() and not hasattr(cog, "_tool_watch")

        async def work():
            raise AssertionError("the model was asked to read for the notes")

        try:
            await cog._politely(work)
        except RuntimeError as exc:
            assert "switched off" in str(exc)
        else:
            raise AssertionError("a job got through to the model")

        # Left out of the settings, as in a settings file from before this, note taking is on.
        cog.cfg = SimpleNamespace(interval_minutes=30)
        assert not cog.off
    run(go())
