"""The real model, on made-up notes. Slow, and skipped unless a model server is running.

These check that the wording of each request still gets usable output from
an actual model. Its answers vary from run to run, so the checks are loose:
that the clearly restricted note is marked and the ordinary ones are not,
not that any particular sentence comes back.

Run them with the bot running (they use its model server), or point
MODEL_URL at any llama.cpp server:

    pytest tests/test_model.py
"""
import os
import urllib.request

import pytest

from conftest import default_settings, run
from rp import content, correct
from rp.collate import CANON_NOTES, CANON_TEXT, OBSERVED, Collator, SourceMessage, parse_sheet
from rp.discuss import build_messages, gather
from services.llm import GenParams, LlamaCppBackend

SETTINGS = default_settings()
URL = os.environ.get("MODEL_URL", f"http://127.0.0.1:{SETTINGS.llama.port}")


def _server_is_up() -> bool:
    try:
        with urllib.request.urlopen(f"{URL}/health", timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


pytestmark = [pytest.mark.model, pytest.mark.skipif(not _server_is_up(), reason=f"no model server at {URL}")]

# The restricted notes say that explicit material exists without containing any.
PLAIN = ["Wren keeps the Gull Rock lighthouse.", "Wren and Thistle are married and bicker fondly.",
         "Wren lost two fingers to frostbite as a child.", "Wren killed a smuggler in self-defence last winter."]
EXPLICIT = ["Wren's nights with Thistle are described in sexually explicit detail, act by act.",
            "Wren once tortured a captive, and the wounds are described graphically, down to exposed bone."]


def with_model(work):
    async def go():
        llm = LlamaCppBackend(URL, "local")
        try:
            return await work(llm)
        finally:
            await llm.aclose()

    return run(go())


@pytest.fixture
def cfg(collator_cfg):
    collator_cfg.max_tokens = SETTINGS.collate.max_tokens
    collator_cfg.chunk_chars = SETTINGS.collate.chunk_chars
    return collator_cfg


def test_notes_are_taken_from_a_description(docs, cfg):
    text = ("Wren is the keeper of the Gull Rock lighthouse. She took over from her aunt nine years ago, is left-handed, "
            "and distrusts the ferrymen's guild.")

    async def work(llm):
        return await Collator(docs, llm, cfg).ingest([SourceMessage(1, "wren", "Dana", text, False, "Saltmere")], "canon")

    added = with_model(work)
    sections = parse_sheet(docs.character_sheet("Wren"))[1]
    assert added["characters"] >= 2
    assert "lighthouse" in sections[CANON_NOTES].lower() and CANON_TEXT in sections


def test_one_of_a_species_gets_their_own_sheet_and_the_species_keeps_only_what_is_true_of_all(docs, sheet, cfg):
    sheet("Marsh Hound", **{CANON_NOTES: "- Marsh Hounds are grey, long-legged dogs of the salt flats."})
    docs.set_species("Marsh Hound", True)
    text = ("Moss is a Marsh Hound who guards the ferry landing at night. He is missing his left ear and will not "
            "take food from strangers. Marsh Hounds hunt in threes and cannot cross salt water.")

    async def work(llm):
        return await Collator(docs, llm, cfg).ingest([SourceMessage(1, "the-ferry", "Dana", text, False, "Saltmere")], "lore")

    with_model(work)
    moss = docs.character_sheet("Moss").lower()
    kind = parse_sheet(docs.character_sheet("Marsh Hound"))[1]
    assert "ferry" in moss or "ear" in moss, "the individual has a sheet under his own name"
    assert not any(word in " ".join(kind.values()).lower() for word in ("left ear", "strangers", "ferry landing")), (
        "what is true of Moss alone is not filed as true of every Marsh Hound")


def test_two_characters_described_together_get_a_sheet_each(docs, cfg):
    text = ("Ada and Bram are cousins who share the old customs house. Ada mends clocks and never raises her voice. "
            "Bram is afraid of deep water and keeps the accounts.")

    async def work(llm):
        return await Collator(docs, llm, cfg).ingest([SourceMessage(1, "characters", "Dana", text, False, "Saltmere")], "canon")

    with_model(work)
    names = docs.character_names()
    assert "Ada" in names and "Bram" in names and not any(" and " in name for name in names)
    assert "clock" in docs.character_sheet("Ada").lower() and "water" in docs.character_sheet("Bram").lower()
    assert "clock" not in docs.character_sheet("Bram").lower()


def test_the_model_finds_species_in_notes_and_leaves_individuals_out(docs, cfg):
    text = "\n".join([
        "# Saltmere",
        "- Marsh Hounds hunt in threes on the salt flats.",
        "- The ferry guild employs several androids as clerks.",
        "# Tavi",
        "- Tavi is a shiny Eevee who works at the Gull Rock lighthouse with Wren.",
        "- Tavi has a rival, a Charizard called Ember, who serves Captain Holt of the Harbour Watch.",
        "- Wren, a human, once traded a brass key to an elf from Northmere.",
    ])

    async def work(llm):
        return await Collator(docs, llm, cfg).species_in(text)

    found = {name.lower() for name in with_model(work)}
    assert {"eevee", "charizard", "marsh hound"} <= found, found
    assert not found & {"tavi", "wren", "ember", "saltmere", "northmere", "captain holt", "gull rock"}, found


def test_the_model_tells_restricted_notes_from_ordinary_ones(docs, sheet, cfg):
    path = sheet("Wren", **{CANON_NOTES: "\n".join(f"- {n}" for n in [PLAIN[0], EXPLICIT[0], PLAIN[1], PLAIN[2]]),
                            OBSERVED: "\n".join(f"- {n}" for n in [EXPLICIT[1], PLAIN[3]])})

    async def work(llm):
        return await Collator(docs, llm, cfg).review_content_of(path, SETTINGS.content.restricted_means)

    judged, _ = with_model(work)
    sections = parse_sheet(path.read_text(encoding="utf-8"))[1]
    marked = [content.plain(n[2:]) for s in (CANON_NOTES, OBSERVED) for n in sections[s].splitlines() if n.startswith("- " + content.MARK)]
    assert judged == 6
    assert set(EXPLICIT) <= set(marked), "both explicit notes should be marked"
    assert not set(PLAIN) & set(marked), "no ordinary note should be"


@pytest.fixture
def lighthouse(docs, sheet):
    (docs.root / "premise.md").write_text("Saltmere is a chain of fog-bound islands. Each keeps a lighthouse.", encoding="utf-8")
    sheet("Wren", **{CANON_NOTES: "- Wren holds the only key to the lamp room.\n- Wren distrusts the ferrymen's guild.",
                     OBSERVED: "- Wren is afraid of deep water."})
    sheet("Rook", **{CANON_NOTES: "- Rook is a locksmith on Gull Rock."})
    return docs


def ask(llm, docs, question):
    found = gather(docs, question, SETTINGS.discuss.context_chars)
    return llm.chat(build_messages(question, found, SETTINGS.discuss.max_words),
                    GenParams(max_tokens=SETTINGS.discuss.max_tokens, temperature=SETTINGS.discuss.temperature))


def test_discuss_answers_from_the_notes(lighthouse):
    answer = with_model(lambda llm: ask(llm, lighthouse, "Who holds the key to the lighthouse lamp?")).text
    assert "Wren" in answer and "key" in answer.lower()


def test_discuss_says_when_the_notes_do_not_cover_something(lighthouse):
    answer = with_model(lambda llm: ask(llm, lighthouse, "What is Wren's favourite food?")).text.lower()
    assert any(phrase in answer for phrase in ("not mention", "no mention", "do not", "don't", "not cover", "no information", "not specified", "not state"))


def test_correct_proposes_a_small_change(lighthouse):
    found = gather(lighthouse, "Is Wren afraid of anything?", 6000)
    discussion = correct.Discussion("Is Wren afraid of anything?", "Wren is afraid of deep water.", found.notes, found.sources)
    offered = correct.offered_names(discussion)

    async def work(llm):
        from rp.collate import parse_json_reply
        result = await llm.chat(
            correct.build_messages(discussion, "That is all correct, but Wren also keeps a grey cat called Soot.", offered),
            GenParams(max_tokens=correct.MAX_TOKENS, temperature=0.2, top_p=0.9, repeat_penalty=1.0, json_schema=correct.SCHEMA))
        return correct.read_changes(parse_json_reply(result.text), discussion, offered)

    changes, why = with_model(work)
    assert changes, why
    assert len(changes) <= 2 and any(c["kind"] == "add" and "cat" in c["new"].lower() for c in changes)
