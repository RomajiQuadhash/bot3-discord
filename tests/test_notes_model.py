"""A model of its own for note-taking, apart from the one that writes replies."""
import asyncio
import logging
import tomllib
from pathlib import Path
from types import SimpleNamespace

import bot as botmod
import cogs.collation as collation_cog
from conftest import run
from rp import status
from services.llm import LlamaCppBackend, in_the_clear


# --- the settings ----------------------------------------------------------------------------
def test_by_default_one_model_does_both_jobs():
    # The shipped defaults alone: this machine's own settings may name a server.
    shipped = tomllib.loads((Path(botmod.__file__).parents[1] / "settings.toml").read_text(encoding="utf-8"))["notes_llm"]
    assert shipped["url"] == "" and shipped["same_machine"] is False
    replies = object()
    bot = SimpleNamespace(settings=SimpleNamespace(notes_llm=SimpleNamespace(**shipped)), llm=replies, notes_llm=None,
                          logger=logging.getLogger("test"))
    botmod.Bot._start_notes_llm(bot)
    assert bot.notes_llm is replies


def started_with(monkeypatch, caplog, url, key=""):
    monkeypatch.setattr(botmod, "config", lambda name, default="": key if name == "NOTES_LLM_API_KEY" else default)
    named = SimpleNamespace(url=url, model="big-model", same_machine=False, timeout_seconds=900)
    bot = SimpleNamespace(settings=SimpleNamespace(notes_llm=named), llm=object(), notes_llm=None, logger=logging.getLogger("test"))
    with caplog.at_level(logging.INFO):
        botmod.Bot._start_notes_llm(bot)
    return bot


def test_a_server_named_for_notes_gets_them_and_its_key_comes_from_the_env_file(monkeypatch, caplog):
    bot = started_with(monkeypatch, caplog, "http://127.0.0.1:8178/", key="s3cret")
    assert isinstance(bot.notes_llm, LlamaCppBackend) and bot.notes_llm is not bot.llm
    assert bot.notes_llm.base_url == "http://127.0.0.1:8178" and bot.notes_llm.model == "big-model"
    assert bot.notes_llm._headers == {"Authorization": "Bearer s3cret"}
    assert bot.notes_llm._timeout.total == 900
    assert "Notes are taken by big-model" in caplog.text
    assert "s3cret" not in caplog.text and "unencrypted" not in caplog.text


def test_no_key_is_sent_where_none_is_set(monkeypatch, caplog):
    assert started_with(monkeypatch, caplog, "http://127.0.0.1:8178").notes_llm._headers == {}
    assert LlamaCppBackend("http://127.0.0.1:8177")._headers == {}


def test_it_warns_when_the_notes_would_cross_a_network_unencrypted(monkeypatch, caplog):
    started_with(monkeypatch, caplog, "http://203.0.113.9:8080")
    assert "unencrypted" in caplog.text and "SSH tunnel" in caplog.text


def test_which_addresses_are_in_the_clear():
    assert in_the_clear("http://203.0.113.9:8080") and in_the_clear("http://gpu.example.net")
    assert not in_the_clear("https://gpu.example.net")
    # A tunnel ends on this machine.
    assert not in_the_clear("http://127.0.0.1:8178") and not in_the_clear("http://localhost:8178")
    assert not in_the_clear("http://[::1]:8178")


# --- taking turns with replies -----------------------------------------------------------------
def notes_cog(same_machine, apart=True):
    cog = collation_cog.Collation.__new__(collation_cog.Collation)
    replies = object()
    cog.bot = SimpleNamespace(
        llm=replies, notes_llm=object() if apart else replies, llm_lock=asyncio.Lock(),
        replies_idle=asyncio.Event(), reply_wanted=asyncio.Event(),
        settings=SimpleNamespace(notes_llm=SimpleNamespace(same_machine=same_machine)),
    )
    cog.logger, cog._progress = logging.getLogger("test"), None
    return cog


def test_notes_taken_on_another_machine_do_not_wait_for_replies():
    async def go():
        cog = notes_cog(same_machine=False)
        # A reply holds the model here and more are waiting: none of that concerns the other machine.
        await cog.bot.llm_lock.acquire()
        cog.bot.reply_wanted.set()

        async def work():
            return "done"

        assert await asyncio.wait_for(cog._politely(work), timeout=1) == "done"
    run(go())


def test_a_second_model_on_this_machine_still_takes_turns():
    async def go():
        cog = notes_cog(same_machine=True)
        assert not cog._notes_elsewhere()
        cog.bot.replies_idle.set()
        held = []

        async def work():
            held.append(cog.bot.llm_lock.locked())
            return "done"

        assert await cog._politely(work) == "done" and held == [True]
        assert not notes_cog(same_machine=False, apart=False)._notes_elsewhere(), "one model: nothing is elsewhere"
    run(go())


# --- /status -------------------------------------------------------------------------------------
def test_status_says_which_model_takes_the_notes_when_it_is_another(docs):
    now = 1_800_000_000.0
    facts = {"now": now, "started": now - 60, "model": "model.gguf", "write_tps": 6.8, "keep_awake": True, "replying": False,
             "activity": None, "queued": [], "last_run_at": 0, "last_summary": "", "next_check": 100, "characters": 1,
             "worlds": 0, "replies": (0, ""), "problems": (0, 0, ""),
             "restricted": (*status.restricted_counts(docs.root), "restricted notes are left out here")}
    assert "Notes are taken" not in status.render(facts)
    text = status.render({**facts, "notes_model": "big-model"})
    assert "Model: model.gguf, writing at 6.8 tokens/s. Notes are taken by big-model, on a server of its own. Keeping" in text
    assert "Note taking is switched off for this run. Keeping" in status.render({**facts, "notes_off": True})
