"""A sample of notes in a side folder, for setting one note-taking model beside another."""
import json

import cogs.collation as collation_cog
from conftest import run
from rp.collate import CANON_NOTES, OBSERVED, parse_sheet
from rp.docs import DocsStore
from test_rebuild import Reading, rebuild_cog

# Unlike enough that none is taken for a repeat of another.
CANON = ["Wren keeps the Gull Rock lighthouse.", "Wren was born in the fen country.", "Wren owes the chandler nine silver."]
LORE = ["Wren sold a brass key at the fair.", "Wren refused to board the ferry.", "Wren whistled for the harbour dog.",
        "Wren buried a tin box under the quay."]


def sample_cog(docs, cfg, monkeypatch):
    monkeypatch.setattr(collation_cog, "Collator", Reading)
    cfg.chunk_chars = 30  # one message to a batch
    return rebuild_cog(docs, cfg, canon=CANON, lore=LORE, since_seen={})


def notes_in(folder, name="Wren"):
    sections = parse_sheet(DocsStore(folder).character_sheet(name))[1]
    return [*sections.get(CANON_NOTES, "").splitlines(), *sections.get(OBSERVED, "").splitlines()]


def test_a_sample_is_taken_into_its_own_folder_and_the_live_notes_are_left_alone(docs, sheet, collator_cfg, monkeypatch):
    async def go():
        sheet("Wren", **{CANON_NOTES: "- Wren kept bees once."})
        cog = sample_cog(docs, collator_cfg, monkeypatch)
        before = docs.character_sheet("Wren")
        assert cog.start_sample("", 0, "Big Model v2!") == "big-model-v2"
        await cog._sample_task

        folder = docs.root / "samples" / "big-model-v2"
        assert len(notes_in(folder)) == 7, "every message, from the descriptions and the roleplay"
        assert "- Wren kept bees once." not in notes_in(folder), "it starts with no notes: all of them are this model's"
        assert docs.character_sheet("Wren") == before
        assert cog.collator.checkpoint() == {}, "nothing counts as read for the bot's own notes"
        assert not (docs.root / "state" / "sample.json").exists()
        summary = (folder / "summary.txt").read_text(encoding="utf-8")
        assert "Messages read: 7" in summary and "Notes taken: 7" in summary and "Character sheets: 1" in summary
        assert len(cog.told) == 1 and cog.told[0].startswith('-# The sample "big-model-v2" is done: 7 messages read')
        assert "My own notes were not changed." in cog.told[0]
    run(go())


def test_a_sample_can_be_one_place_and_only_so_many_messages(docs, collator_cfg, monkeypatch):
    async def go():
        cog = sample_cog(docs, collator_cfg, monkeypatch)
        cog.start_sample("#Harbour, somewhere-else", 0, "one-place")
        await cog._sample_task
        assert notes_in(docs.root / "samples" / "one-place") == [f"- {text}" for text in LORE]

        cog.start_sample("", 4, "first-four")
        await cog._sample_task
        # Descriptions come first, then roleplay, oldest first, until the limit.
        assert notes_in(docs.root / "samples" / "first-four") == [f"- {text}" for text in [*CANON, LORE[0]]]
    run(go())


def test_a_sample_knows_the_species_and_what_names_mean(docs, collator_cfg, monkeypatch):
    async def go():
        docs.set_species("Marsh Hound", True)
        docs.set_person("dana_posts", True)
        docs.set_word("saltwine", True)
        cog = sample_cog(docs, collator_cfg, monkeypatch)
        cog.start_sample("", 1, "names")
        await cog._sample_task
        side = DocsStore(docs.root / "samples" / "names")
        assert side.species() == ["Marsh Hound"] and side.species_names() == [], "known by name, with nothing on file"
        assert side.confirmed_people() == ["dana_posts"] and side.words() == ["saltwine"]
    run(go())


def test_a_sample_carries_on_after_a_restart_and_a_finished_one_is_not_taken_twice(docs, collator_cfg, monkeypatch):
    async def go():
        cog = sample_cog(docs, collator_cfg, monkeypatch)
        real, calls = cog._politely, []

        async def stops_at_the_third(make_work):
            if len(calls) == 2:
                raise RuntimeError("the bot was stopped")
            calls.append(1)
            return await real(make_work)

        cog._politely = stops_at_the_third
        cog.start_sample("", 0, "resumed")
        await cog._sample_task  # the failure is logged, as it would be
        folder = docs.root / "samples" / "resumed"
        assert len(notes_in(folder)) == 2 and not json.loads((folder / "done.json").read_text(encoding="utf-8")).get("finished")
        assert (docs.root / "state" / "sample.json").exists(), "still asked for"

        # The next start finds the request and reads only what was left.
        again = sample_cog(docs, collator_cfg, monkeypatch)
        await again._carry_on_sample()
        assert len(notes_in(folder)) == 7 and notes_in(folder) == [f"- {text}" for text in [*CANON, *LORE]]
        assert "Messages read: 7" in (folder / "summary.txt").read_text(encoding="utf-8")

        assert again.start_sample("", 0, "resumed") == "", "a finished sample keeps its folder to itself"
        await again._carry_on_sample()  # nothing is asked for: nothing happens
        assert len(again.told) == 1
    run(go())


def test_a_label_becomes_a_safe_folder_name():
    label = collation_cog.Collation.sample_label
    assert label("  Mistral Small 24B (Q5)  ") == "mistral-small-24b--q5"
    assert label("../../elsewhere") == "elsewhere" and "/" not in label("a/b\\c")
    assert label("").startswith("sample-20")
