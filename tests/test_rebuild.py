"""Reading everything again: the full rebuild, and a name that means one individual in one place."""
import asyncio
import json
import logging
from types import SimpleNamespace

import cogs.collation as collation_cog
from conftest import run
from rp.collate import CANON_NOTES, OBSERVED, OWNER_NOTES, Collator, SourceMessage, merge_rebuilt, parse_sheet, transcript
from rp.content import MARK
from rp.rules import ChannelRules, Rule, normalise


# --- channel rules ---------------------------------------------------------------------------
def test_a_sign_in_front_of_a_number_is_part_of_a_channel_groups_name():
    assert normalise("World +1") != normalise("World -1") != normalise("World 1")
    assert normalise("#Side Stories") == normalise("side_stories") == normalise("side-stories") == "side-stories"
    assert normalise("side-stories-2") == "side-stories-2"


def test_a_rule_can_say_a_name_means_one_individual_here(tmp_path):
    (tmp_path / "channel-rules.toml").write_text('["World +1"]\nnames = { Ditto = "God Ditto" }\n', encoding="utf-8")
    rules = ChannelRules(tmp_path).load()
    assert ChannelRules.lookup(rules, "temple", "", "World +1").names == {"Ditto": "God Ditto"}
    assert not ChannelRules.lookup(rules, "temple", "", "World -1")


class Extracting(Collator):
    async def extract(self, messages, kind, rule=Rule()):
        return self.answer, False


def test_a_name_shared_with_a_species_is_filed_under_the_individual_in_that_world(docs, collator_cfg):
    docs.set_species("Ditto", True)
    rule = Rule(names={"Ditto": "God Ditto"})
    collator = Extracting(docs, None, collator_cfg)
    collator.answer = {"characters": [{"name": "Ditto", "facts": ["Ditto reshaped every living thing.", "God Ditto sleeps under the temple."]}],
                       "world": ["The temple was raised to Ditto."]}
    batch = [SourceMessage(1, "temple", "Dana", "Ditto reshaped every living thing. God Ditto sleeps under the temple.", False, "World +1")]
    run(collator.ingest(batch, "canon", rule))
    god = parse_sheet(docs.character_sheet("God Ditto"))[1][CANON_NOTES].splitlines()
    assert god == ["- God Ditto reshaped every living thing.", "- God Ditto sleeps under the temple."]
    assert docs.species_sheet("Ditto").strip() == "# Ditto", "nothing was filed as true of the whole kind"
    assert "The temple was raised to God Ditto." in (docs.root / "worlds" / "world-plus-1.md").read_text(encoding="utf-8")
    # Elsewhere the same report is about the kind, as before.
    run(collator.ingest([SourceMessage(2, "meadow", "Dana", "Ditto reshaped every living thing.", False, "World 0")], "canon"))
    assert "reshaped every living thing" in docs.species_sheet("Ditto")


def test_the_model_is_told_the_name_is_an_individual_here_and_not_a_kind(docs, collator_cfg):
    docs.set_species("Ditto", True)
    docs.set_species("Marsh Hound", True)
    seen = {}

    class Listening(Collator):
        async def _ask(self, instructions, content, schema):
            seen["text"] = content
            return {"characters": [], "world": []}, False

    collator_cfg.chunk_chars = 4000
    batch = [SourceMessage(1, "temple", "Dana", "Ditto keeps a Marsh Hound.", False, "World +1")]
    run(Listening(docs, None, collator_cfg).extract(batch, "canon", Rule(names={"Ditto": "God Ditto"})))
    assert 'Here "Ditto" is one individual, a character, to be reported under the name "God Ditto".' in seen["text"]
    assert "not characters: Marsh Hound." in seen["text"]
    assert "Ditto" not in transcript(batch, 4000, Rule())[: len("(from: temple, in the world: World +1)")]


def test_a_note_records_the_id_of_the_channel_it_came_from(docs, collator_cfg):
    # Two channels of one name, in two groups.
    collator = Extracting(docs, None, collator_cfg)
    collator.answer = {"characters": [{"name": "Wren", "facts": ["Wren sold a brass key."]}], "world": []}
    run(collator.ingest([SourceMessage(50, "harbour", "Dana", "Wren sold a brass key at the fair.", False, "Saltmere", 801)], "lore"))
    collator.answer = {"characters": [{"name": "Wren", "facts": ["Wren mended the ferry."]}], "world": []}
    run(collator.ingest([SourceMessage(20, "harbour", "Dana", "Wren mended the ferry by night.", False, "Northmere", 802)], "lore"))
    log = [json.loads(line) for line in (docs.root / "state" / "provenance.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {(entry["channel"], entry["first"]) for entry in log} == {(801, 50), (802, 20)}

    # Each is read again from its own first message, not from the earliest under the shared name.
    cog = collation_cog.Collation.__new__(collation_cog.Collation)
    cog.docs = docs
    first = cog._first_read()
    assert first == {801: 50, 802: 20}
    assert cog._since(first, SimpleNamespace(id=801, name="harbour")) == 50
    assert cog._since(first, SimpleNamespace(id=802, name="harbour")) == 20
    # A note from before IDs were recorded is found by name, and the earlier of the two counts.
    assert cog._since({"harbour": 30, 801: 50}, SimpleNamespace(id=801, name="harbour")) == 30
    assert cog._since(first, SimpleNamespace(id=9, name="elsewhere")) is None


def test_notes_from_before_ids_were_recorded_are_given_their_channels(docs, collator_cfg):
    import discord

    class Place:
        def __init__(self, id, name, group="", holds=()):
            self.id, self.name, self.group, self.holds, self.asked = id, name, group, set(holds), 0

        async def fetch_message(self, message_id):
            self.asked += 1
            if message_id not in self.holds:
                raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "unknown message")

    async def go():
        alone = Place(1, "lighthouse", "Saltmere")
        south, north = Place(2, "harbour", "Saltmere"), Place(3, "harbour", "Northmere")
        # Description channels: their groups are not worlds, so only the message says which.
        bios_a, bios_b = Place(4, "bios", "Zero", holds={70}), Place(5, "bios", "One", holds={81, 95})
        cog = collation_cog.Collation.__new__(collation_cog.Collation)
        cog.docs, cog.logger, cog._running = docs, logging.getLogger("test"), asyncio.Lock()
        cog._job, cog._job_detail, cog._job_since = "", "", 0.0
        cog.bot = SimpleNamespace(world_of=lambda place: place.group if place.name != "bios" else "")
        cog._sources = lambda: {"canon": [10], "lore": [20]}
        cog._names_of = lambda place: (place.name, "", place.group)

        async def expand(channel_id):
            return [bios_a, bios_b] if channel_id == 10 else [alone, south, north]

        cog._expand = expand
        log = docs.root / "state" / "provenance.jsonl"
        entries = [
            {"fact": "a", "source": "lighthouse", "world": "Saltmere", "first": 11, "last": 12},
            {"fact": "b", "source": "harbour", "world": "northmere", "first": 21, "last": 22},
            {"fact": "c", "source": "bios", "world": "", "first": 70, "last": 71},
            {"fact": "d", "source": "bios", "world": "", "first": 70, "last": 71},
            {"fact": "e", "source": "bios", "world": "", "first": 80, "last": 81},  # its first message is gone
            {"fact": "f", "source": "bios", "world": "", "first": 60, "last": 61},  # both are gone
            {"fact": "g", "source": "a-channel-that-is-gone", "world": "", "first": 5, "last": 6},
            {"fact": "h", "source": "harbour", "world": "Saltmere", "first": 31, "last": 32, "channel": 777},
        ]
        log.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")

        said = await cog.fill_in_channels()
        assert said == ("Recorded the channel for 5 note sources that had only a channel's name; "
                        "for 1 the channel could not be told.")
        after = {entry["fact"]: entry.get("channel") for entry in map(json.loads, log.read_text(encoding="utf-8").splitlines())}
        assert after == {"a": 1, "b": 3, "c": 4, "d": 4, "e": 5, "f": 0, "g": None, "h": 777}
        assert alone.asked == south.asked == north.asked == 0, "a name or a world settled those without asking"
        assert (docs.root / "state" / "provenance-before-channel-ids.jsonl").read_text(encoding="utf-8").count('"channel"') == 1

        # Nothing left to find is nothing done: the one tried and not found is not asked about again.
        asked = bios_a.asked, bios_b.asked
        cog._sources = lambda: {"canon": [10], "lore": []}
        assert await cog.fill_in_channels() == "" and (bios_a.asked, bios_b.asked) == asked
    run(go())


# --- long notes -------------------------------------------------------------------------------------
LONG = ("Wren keeps the Gull Rock lighthouse and has done since the storm of the ninth year. Wren is left-handed and "
        "mends nets with a bone needle. Wren owes the chandler for forty fathoms of tarred rope.")
PARTS = ["Wren keeps the Gull Rock lighthouse and has done since the storm of the ninth year.",
         "Wren is left-handed and mends nets with a bone needle.",
         "Wren owes the chandler for forty fathoms of tarred rope."]


class Splitting(Extracting):
    """A note-taker whose model splits a long note as the test says."""

    split, cut_off, asked = PARTS, False, 0

    async def _ask(self, instructions, text, schema):
        assert "one long note about Wren" in instructions and "(restricted)" not in text
        self.asked += 1
        return {"facts": list(self.split)}, self.cut_off


def test_a_long_note_is_split_into_single_facts_as_it_is_taken(docs, collator_cfg):
    collator_cfg.split_notes_over = 120
    collator = Splitting(docs, None, collator_cfg)
    collator.answer = {"characters": [{"name": "Wren", "facts": [LONG, "Wren sold a brass key."]}], "world": []}
    run(collator.ingest([SourceMessage(1, "harbour", "Dana", LONG, False, "Saltmere", 801)], "lore"))
    assert parse_sheet(docs.character_sheet("Wren"))[1][OBSERVED].splitlines() == [f"- {part}" for part in [*PARTS, "Wren sold a brass key."]]
    assert collator.asked == 1, "the short note was not sent to be split"
    # Each part is on record as coming from where the whole did.
    log = [json.loads(line) for line in (docs.root / "state" / "provenance.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {entry["fact"] for entry in log} == {*PARTS, "Wren sold a brass key."} and {entry["channel"] for entry in log} == {801}


def test_a_split_that_loses_or_adds_something_is_not_kept(docs, collator_cfg):
    collator_cfg.split_notes_over = 120
    collator = Splitting(docs, None, collator_cfg)
    for answer, why in (
        ([PARTS[0]], "one note is no split"),
        ([PARTS[0], "Wren is left-handed."], "most of it is gone"),
        ([*PARTS, "Wren secretly fears the sea and dreams of leaving for the inland cities."], "something was made up"),
        ([], "no answer"),
    ):
        collator.split = answer
        assert run(collator.split_note("Wren", LONG)) == [LONG], why
    collator.split, collator.cut_off = PARTS, True
    assert run(collator.split_note("Wren", LONG)) == [LONG], "an answer that ran out of room"
    collator.cut_off = False
    assert run(collator.split_note("Wren", MARK + LONG)) == [MARK + part for part in PARTS], "the parts of a restricted note are restricted"
    collator_cfg.split_notes_over = 0
    assert not collator.too_long(LONG), "0 turns it off"


def test_long_notes_already_on_file_are_split_once(docs, sheet, collator_cfg):
    async def go():
        collator_cfg.split_notes_over = 120
        stubborn = "Wren " + "walked the long shore road past the salt pans and the drying racks " * 3 + "to market."
        sheet("Wren", **{OWNER_NOTES: f"- {LONG} And more besides, in the owner's own words.",
                         CANON_NOTES: f"- Wren has grey eyes.\n- {LONG}\n- Wren speaks softly.", OBSERVED: f"- {stubborn}"})
        (docs.root / "state" / "provenance.jsonl").write_text(json.dumps(
            {"file": "characters/wren.md", "section": CANON_NOTES, "fact": LONG, "source": "bios", "world": "", "kind": "canon",
             "first": 5, "last": 6, "channel": 801}) + "\n", encoding="utf-8")
        cog = collation_cog.Collation.__new__(collation_cog.Collation)
        cog.docs, cog.logger, cog._running = docs, logging.getLogger("test"), asyncio.Lock()
        cog._job, cog._job_detail, cog._job_since = "", "", 0.0
        cog.collator = Splitting(docs, None, collator_cfg)
        cog._backup_sheets = lambda: None

        async def politely(make_work):
            return await make_work()

        cog._politely = politely
        # The model splits the first well, and makes a poor job of the second.
        real = cog.collator._ask

        async def ask(instructions, text, schema):
            cog.collator.split = PARTS if text == LONG else [text[:40]]
            return await real(instructions, text, schema)

        cog.collator._ask = ask
        said = await cog.split_long_notes()
        assert said == "Looked at 2 long notes and split 1 of them into 3 single facts. 1 were left as they were."
        sections = parse_sheet(docs.character_sheet("Wren"))[1]
        assert sections[CANON_NOTES].splitlines() == [f"- {n}" for n in ["Wren has grey eyes.", *PARTS, "Wren speaks softly."]]
        assert sections[OBSERVED] == f"- {stubborn}" and "owner's own words" in sections[OWNER_NOTES], "a person's note is left alone"
        log = [json.loads(line) for line in (docs.root / "state" / "provenance.jsonl").read_text(encoding="utf-8").splitlines()]
        assert [entry["fact"] for entry in log] == [LONG, *PARTS] and all(entry["channel"] == 801 for entry in log)
        assert "Split a note on **Wren** into 3" in (docs.root / "tidy-report.md").read_text(encoding="utf-8")

        asked = cog.collator.asked
        assert await cog.split_long_notes() == "" and cog.collator.asked == asked, "neither is tried a second time"
    run(go())


# --- putting a rebuild into the live notes ---------------------------------------------------------
def test_a_full_rebuild_replaces_what_was_seen_in_roleplay_and_keeps_the_owners_notes():
    live = {OWNER_NOTES: "- Mine.", CANON_NOTES: "- Old canon.", OBSERVED: f"- Seen once.\n- {MARK}Seen and restricted.\n- From an art channel."}
    rebuilt = {CANON_NOTES: "- New canon.", OBSERVED: "- Seen once.\n- Seen and restricted.\n- Seen on the second reading."}
    merged = merge_rebuilt(live, rebuilt, observed=True)
    assert merged[OWNER_NOTES] == "- Mine." and merged[CANON_NOTES] == "- New canon."
    assert merged[OBSERVED].splitlines() == ["- Seen once.", f"- {MARK}Seen and restricted.", "- Seen on the second reading."]
    assert merge_rebuilt(live, rebuilt)[OBSERVED] == live[OBSERVED], "a rebuild of the descriptions alone leaves roleplay notes be"
    assert OBSERVED not in merge_rebuilt(live, {CANON_NOTES: "- New canon."}, observed=True)


# --- the job itself, on stand-ins -------------------------------------------------------------------
class Reading(Collator):
    """Takes one note per message: whatever the message says."""

    async def extract(self, messages, kind, rule=Rule()):
        return {"characters": [{"name": "Wren", "facts": [m.text for m in messages]}], "world": []}, False


def rebuild_cog(docs, cfg, canon, lore, since_seen):
    cog = collation_cog.Collation.__new__(collation_cog.Collation)
    cog.docs, cog.cfg, cog.logger = docs, cfg, logging.getLogger("test")
    cog.collator = Reading(docs, None, cfg)
    cog.told = []

    async def send(text, **options):
        cog.told.append(text)

    cog.bot = SimpleNamespace(llm=None, dev_id=1, get_user=lambda user_id: SimpleNamespace(send=send))
    cog._running = asyncio.Lock()
    cog._job, cog._job_detail, cog._job_since = "", "", 0.0
    cog.said = []
    cog.rules = SimpleNamespace(load=lambda: {"harbour": Rule(note="Read with care.")})
    sources = {1: SimpleNamespace(id=1, name="descriptions"), 2: SimpleNamespace(id=2, name="harbour")}
    texts = {1: canon, 2: lore}

    async def politely(make_work):
        return await make_work()

    async def notice(text):
        cog.said.append(text)

    async def expand(channel_id):
        return [sources[channel_id]]

    async def new_messages(source, kind, from_start=False, since=None):
        since_seen[source.name] = since
        return [SourceMessage(100 + n, source.name, "Dana", text, False, "Saltmere") for n, text in enumerate(texts[source.id])], 199

    cog._politely, cog._notice, cog._expand, cog._new_messages = politely, notice, expand, new_messages
    cog._sources = lambda: {"canon": [1], "lore": [2]}
    cog._rule_for = lambda rules, source: Rule()
    return cog


def test_a_full_rebuild_reads_the_roleplay_again_and_says_so(docs, sheet, collator_cfg, monkeypatch):
    async def go():
        monkeypatch.setattr(collation_cog, "Collator", Reading)
        collator_cfg.chunk_chars = 4000
        sheet("Wren", **{
            OWNER_NOTES: "- Wren is left-handed.",
            CANON_NOTES: "- Wren kept bees once.",
            OBSERVED: "- Wren was drawn with a red scarf in the art channel.\n- Wren sold a brass key.",
        })
        (docs.root / "state" / "provenance.jsonl").write_text(
            json.dumps({"file": "characters/wren.md", "kind": "lore", "source": "harbour", "first": 55, "last": 60, "fact": "x"}) + "\n",
            encoding="utf-8")
        since = {}
        cog = rebuild_cog(docs, collator_cfg, canon=["Wren keeps the Gull Rock lighthouse."], lore=["Wren sold a brass key."], since_seen=since)
        summary = await cog.rebuild_everything()

        wren = parse_sheet(docs.character_sheet("Wren"))[1]
        assert wren[OWNER_NOTES] == "- Wren is left-handed."
        assert wren[CANON_NOTES] == "- Wren keeps the Gull Rock lighthouse."
        # Only what the roleplay channels read today still say is left.
        assert wren[OBSERVED] == "- Wren sold a brass key."
        # Roleplay is read again from the first message notes were ever taken from; descriptions, from the start.
        assert since == {"descriptions": None, "harbour": 55}
        assert cog.said and cog.said[0].startswith("Starting a full rebuild of my notes.") and "many hours" in cog.said[0]
        assert summary.startswith("Rebuilt all of my notes: re-read 2 messages from the description and roleplay channels")
        assert json.loads((docs.root / "state" / "rules-applied.json").read_text(encoding="utf-8")) == {
            "harbour": Rule(note="Read with care.").fingerprint()}
        assert list((docs.root / "_superseded").glob("*-before-rules/characters/wren.md"))
        assert not (docs.root / "state" / "rebuild").exists()
        assert cog.collator.checkpoint() == {"1": 199, "2": 199}
    run(go())


def test_a_rebuild_knows_which_names_are_people_and_words(docs, sheet, collator_cfg, monkeypatch):
    async def go():
        seen = {}

        class Asking(Reading):
            async def extract(self, messages, kind, rule=Rule()):
                seen["people"], seen["words"] = self.docs.confirmed_people(), self.docs.words()
                seen["shared"] = list(self.shared_names)
                return await super().extract(messages, kind, rule)

        monkeypatch.setattr(collation_cog, "Collator", Asking)
        collator_cfg.chunk_chars = 4000
        sheet("Wren", **{CANON_NOTES: "- Wren kept bees once."})
        docs.set_person("dana_posts", True)
        docs.set_word("saltwine", True)
        cog = rebuild_cog(docs, collator_cfg, canon=["Wren keeps the Gull Rock lighthouse."], lore=[], since_seen={})
        cog.collator.shared_names = ["Keeper"]
        await cog.rebuild_canon()
        assert seen == {"people": ["dana_posts"], "words": ["saltwine"], "shared": ["Keeper"]}
    run(go())


def test_a_rebuild_counts_first_and_tells_the_owner_at_each_tenth(docs, sheet, collator_cfg, monkeypatch):
    async def go():
        monkeypatch.setattr(collation_cog, "Collator", Reading)
        collator_cfg.chunk_chars = 30  # one message to a batch
        sheet("Wren", **{CANON_NOTES: "- Wren kept bees once."})
        canon = [f"Wren keeps lighthouse number {n} on the rock." for n in range(4)]
        lore = [f"Wren sold brass key number {n} at the fair." for n in range(6)]
        details = []
        cog = rebuild_cog(docs, collator_cfg, canon=canon, lore=lore, since_seen={})
        real = cog._politely

        async def politely(make_work):
            result = await real(make_work)
            details.append(cog._job_detail)
            return result

        cog._politely = politely
        await cog.rebuild_everything()
        # The count is known before the first batch, so the very first report is a share of the whole.
        assert details[1].startswith("1 of 10 messages re-read (10%)")
        assert "left." in details[5] and details[5].startswith("5 of 10 messages re-read (50%)")
        tenths = [text.split(" is ")[1].split(" done")[0] for text in cog.told]
        assert tenths == ["10%", "20%", "30%", "40%", "50%", "60%", "70%", "80%", "90%"]
        assert all(text.startswith("-# The full rebuild of my notes is ") for text in cog.told), "small print: no part of a scene"
    run(go())


def test_how_often_the_owner_is_told_is_a_setting(docs, sheet, collator_cfg, monkeypatch):
    async def told_with(percent):
        monkeypatch.setattr(collation_cog, "Collator", Reading)
        collator_cfg.chunk_chars = 30  # one message to a batch
        collator_cfg.owner_progress_percent = percent
        canon = [f"Wren keeps lighthouse number {n} on the rock." for n in range(4)]
        lore = [f"Wren sold brass key number {n} at the fair." for n in range(6)]
        cog = rebuild_cog(docs, collator_cfg, canon=canon, lore=lore, since_seen={})
        await cog.rebuild_everything()
        return [text.split(" is ")[1].split(" done")[0] for text in cog.told]

    async def go():
        sheet("Wren", **{CANON_NOTES: "- Wren kept bees once."})
        assert await told_with(25) == ["25%", "50%", "75%"], "after 30%, 50% and 80% of ten messages"
        assert await told_with(50) == ["50%"]
        assert await told_with(0) == [], "0 sends nothing"
    run(go())


def test_a_rebuild_of_the_descriptions_alone_leaves_roleplay_notes_and_stays_quiet(docs, sheet, collator_cfg, monkeypatch):
    async def go():
        monkeypatch.setattr(collation_cog, "Collator", Reading)
        collator_cfg.chunk_chars = 4000
        sheet("Wren", **{CANON_NOTES: "- Wren kept bees once.", OBSERVED: "- Wren sold a brass key."})
        since = {}
        cog = rebuild_cog(docs, collator_cfg, canon=["Wren keeps the Gull Rock lighthouse."], lore=["Not read."], since_seen=since)
        await cog.rebuild_canon()
        wren = parse_sheet(docs.character_sheet("Wren"))[1]
        assert wren[CANON_NOTES] == "- Wren keeps the Gull Rock lighthouse." and wren[OBSERVED] == "- Wren sold a brass key."
        assert since == {"descriptions": None} and cog.said == []
    run(go())
