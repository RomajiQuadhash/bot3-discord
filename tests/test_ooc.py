"""Telling roleplay from out-of-character talk."""
import json
from types import SimpleNamespace

import pytest

import cogs.collation as collation
from rp import ooc
from rp.collate import SourceMessage

NAMES = ["Wren", "Rook"]


@pytest.mark.parametrize("text", ["(back in five)", "( two words )", "((old style", "// aside", "ooc: hello", "[[brb"])
def test_a_message_can_mark_itself_out_of_character(text):
    assert ooc.explicit(text)


@pytest.mark.parametrize("text", ["(sighs) Fine.", "(one) and (two)", "Wren (the keeper) nods.", "()", "Plain narration."])
def test_brackets_must_enclose_the_whole_message(text):
    assert not ooc.explicit(text)


def test_what_follows_a_marker():
    assert ooc.after("--- back to it", "---") == "back to it"
    assert ooc.after("---", "---") == ""
    assert ooc.after("no marker", "---") is None
    assert ooc.after("--- anything", "") is None, "an empty marker turns the feature off"


@pytest.mark.parametrize("text", ["lol that was great", "brb", "https://example.com/map.png", "<@12345> you around?", "@Sam hello", "???"])
def test_chat_shows_signs_of_chat(text):
    assert ooc.chat_like(text, NAMES)


@pytest.mark.parametrize("text", [
    "Wren walks to the door and opens it.", "I open the door.",  # plain narration shows no sign either way
    "*laughs* lol", '"lol," says someone', "lol Wren is so grumpy",  # a sign of roleplay outweighs a sign of chat
])
def test_roleplay_is_not_chat(text):
    assert not ooc.chat_like(text, NAMES)


def test_only_a_long_enough_run_counts():
    flags = [True, True, False, True, True, True, False, True]
    assert ooc.in_chat_run(flags, 3) == [False, False, False, True, True, True, False, False]
    assert not any(ooc.in_chat_run([True] * 5, 0)), "0 turns the guess off"


# --- note-taking leaves out-of-character talk out ---------------------------------
@pytest.fixture
def cog(docs, settings):
    cog = collation.Collation.__new__(collation.Collation)
    cog.bot, cog.cfg, cog.docs = SimpleNamespace(settings=settings), settings.collate, docs
    return cog


def messages(first_id, *texts, proxy=()):
    return [SourceMessage(first_id + k, "harbour", "Dana", text, k in proxy, "Saltmere") for k, text in enumerate(texts)]


def kept(cog, source_id, batch, after=None):
    return [m.text for m in cog._in_character(SimpleNamespace(id=source_id), batch, after, batch[-1].id)]


def test_marked_messages_and_paused_stretches_are_not_for_the_notes(cog):
    batch = messages(1, "Wren trims the lamp.", "(brb)", "// who has the map?", "---", "so, pizza tonight?",
                     "--- Wren opens the shutters.", "-|- Later, Rook locks up.")
    assert kept(cog, 1, batch) == ["Wren trims the lamp.", "Wren opens the shutters.", "Later, Rook locks up."]


def test_a_run_of_chat_is_left_out_but_a_stray_line_is_not(cog):
    batch = messages(1, "Rook fears deep water.", "lol", "omg https://example.com/a.png", "@Sam you around?",
                     "I walk to the door.", "lol", "Wren laughs.")
    assert kept(cog, 2, batch) == ["Rook fears deep water.", "I walk to the door.", "lol", "Wren laughs."]


def test_posts_through_a_character_proxy_are_never_chatter(cog):
    assert len(kept(cog, 3, messages(1, "lol", "brb", "haha", proxy=(0, 1, 2)))) == 3


def test_the_pause_is_remembered_between_reads(cog, docs):
    first = messages(1, "Rook counts his keys.", "---", "what time is it for you")
    assert kept(cog, 4, first) == ["Rook counts his keys."]
    state = json.loads((docs.root / "state" / "ooc-modes.json").read_text(encoding="utf-8"))
    assert state["4"] == {"mode": "ooc", "upto": 3}
    assert kept(cog, 4, messages(10, "still chatting", "--- Wren lights the lamp."), after=3) == ["Wren lights the lamp."]


def test_a_read_that_does_not_follow_on_assumes_roleplay(cog):
    kept(cog, 5, messages(1, "---", "chatter"))
    assert kept(cog, 5, messages(50, "Rook arrives."), after=999) == ["Rook arrives."]


def test_the_chat_guess_can_be_turned_off(cog, settings):
    cog.cfg = SimpleNamespace(**{**vars(settings.collate), "ooc_run": 0})
    assert len(kept(cog, 6, messages(1, "lol", "brb", "haha"))) == 3


# --- instructions to the bot -------------------------------------------------------------
NAMES_ON_FILE = ["Wren", "Rook", "Old Tom Barley"]


def told(text, **kw):
    return ooc.directives(ooc.unwrap(text), NAMES_ON_FILE, **kw).changes


@pytest.mark.parametrize("text", [
    "((the bot should not play Wren))", "(bot, don't play Wren)", "// Bot: hands off Wren please", "ooc: the AI shouldn't control Wren",
    "(I'm playing Wren)", "((I'll take Wren this scene))", "(Wren is mine)", "(let me handle Wren)", "(bot can you not voice Wren)",
])
def test_ways_of_keeping_a_character_for_the_players(text):
    assert told(text) == [("reserve", "Wren")]


@pytest.mark.parametrize("text", ["(the bot can play Wren)", "((bot, you take Wren))", "(bot, Wren is all yours)"])
def test_ways_of_giving_one_back(text):
    assert told(text) == [("release", "Wren")]


@pytest.mark.parametrize("text", [
    "(I'm playing a game tonight)", "(brb, taking the dog out)", "(Wren is my favourite)", "(you can play Wren if you like)",
    "(that was fun)", "(I'm not playing Wren today)",
])
def test_talk_that_is_not_an_instruction_does_nothing(text):
    assert told(text) == []


def test_several_at_once_and_names_not_on_file():
    assert told("(I'm playing Wren, the bot can have Rook)") == [("reserve", "Wren"), ("release", "Rook")]
    assert told("(bot should not play Wren or Rook)") == [("reserve", "Wren"), ("reserve", "Rook")]
    assert told("(the bot must not play Captain Zed)") == [("reserve", "Captain Zed")]
    assert told("(bot, you can play anyone)") == [("release", "")]
    assert ooc.directives("the bot should not play her", NAMES_ON_FILE).unclear


def test_you_means_the_bot_only_when_it_was_spoken_to():
    assert told("(you shouldn't play Wren)") == []
    assert told("(you shouldn't play Wren)", addressed=True) == [("reserve", "Wren")]
    assert told("(don't play Wren)", addressed=True) == [("reserve", "Wren")]
    assert told("(Simulator, stop playing Wren)", bot_names=["Simulator"]) == [("reserve", "Wren")]


def test_unwrapping_an_out_of_character_line():
    assert ooc.unwrap("((slow down))") == "slow down" and ooc.unwrap("// slow down") == "slow down"
    assert ooc.unwrap("[[slow down]]") == "slow down" and ooc.unwrap("OOC: slow down") == "slow down"
