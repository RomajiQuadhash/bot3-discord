"""Who speaks: matching names, and deciding whether the bot replies and as whom."""
import pytest

from rp.cast import decide, find_characters, find_mentions, narrates, same_character, same_name
from rp.collate import base_name, match_sheet
from rp.docs import slugify
from rp.prompt import SceneMessage, build_system_prompt

NAMES = ["Wren", "Rook", "Old Tom Barley", "Thistle"]


def scene(*turns):
    return [SceneMessage(author, text, is_bot) for author, text, is_bot in turns]


# --- names ---------------------------------------------------------------------
def test_only_a_title_may_differ_for_the_same_sheet():
    assert same_name("Vex", "Captain Vex")
    assert not same_name("Rook", "Rook Blackwood")
    assert not same_name("Rook", "Robo-Rook")


def test_a_short_form_might_be_the_same_character():
    assert same_character("Rook", "Rook Blackwood")
    assert not same_character("Rook", "Robo-Rook"), "a hyphenated name is one word"


def test_accents_and_capitals_do_not_matter():
    assert same_name("Zoë", "zoe")


def test_the_most_specific_name_wins_a_mention():
    names = ["Ada", "Robo-Ada", "Old Ada"]
    assert [n for _, n in find_mentions(names, "Robo-Ada waved.")] == ["Robo-Ada"]
    assert [n for _, n in find_mentions(names, "Ada waved.")] == ["Ada"]


@pytest.mark.parametrize("tagged", ["Rook (pat)", "Rook | pat", "Rook - pat", "pat | Rook"])
def test_player_tags_are_dropped(tagged):
    assert base_name(tagged, {"pat"}) == "Rook"


def test_a_hyphen_inside_a_name_is_not_a_tag():
    assert base_name("Jean-Luc") == "Jean-Luc"


def test_a_new_name_goes_to_its_one_longer_form_only_when_unambiguous():
    assert match_sheet("Rook", ["Rook Blackwood", "Wren"]) == "Rook Blackwood"
    assert match_sheet("Rook", ["Rook Blackwood", "Rook Ashdown"]) is None
    assert match_sheet("Robo-Rook", ["Rook"]) is None


def test_signed_world_names_get_different_files():
    assert slugify("+2") != slugify("-2")


def test_a_merged_name_counts_as_the_kept_character():
    assert find_characters(["Wren"], "Is Alternate-Keeper in?", {"Alternate-Keeper": "Wren"}) == [(3, "Wren")]


# --- narrating a character, as against speaking to one ---------------------------
@pytest.mark.parametrize("text", [
    "Rook walks to the door and opens it.",
    "*Rook sighs and puts the key down.*",
    "Rook: Not today.",
    '"Not today," Rook says.',
    "The rain stops. Rook slowly opens the shutter.",
    "Rook is tired, and it shows.",
])
def test_writing_what_a_character_does_narrates_them(text):
    assert narrates("Rook", text)


@pytest.mark.parametrize("text", [
    "Rook, are you there?",
    "Are you there, Rook?",
    "Rook?",
    "I ask Rook about the key.",
    "She waves at Rook and waits.",
    "*waves at Rook*",
    '"Where is Rook going?" I ask.',
    "Hey Rook! Come look at this.",
    "I think Rook knows more than he says.",
])
def test_speaking_to_or_about_a_character_does_not(text):
    assert not narrates("Rook", text)


def test_one_word_of_a_longer_name_is_enough():
    assert narrates("Old Tom Barley", "Barley counted the coins twice.")


@pytest.mark.parametrize("name, text", [
    ("Ada and Bram", "I sit down and wait for the rain to stop."),
    ("The Man from Saltmere", "A man walks in from the cold."),
    ("Old Mother Hale", "My mother was old when she told me that."),
])
def test_an_everyday_word_inside_a_name_does_not_name_the_character(name, text):
    assert find_mentions([name, "Rook"], text) == []
    assert not narrates(name, text)
    # Nobody was named, so nobody is brought into the scene: not as the
    # speaker, and not as a character the model is offered.
    c = decide(scene(("Dana", text, False), ("Dana", "Hello there.", False)), [name, "Rook"], respond="always")
    assert (c.lead, c.cast) == ("", [])
    assert not decide(scene(("Dana", text, False)), [name, "Rook"], respond="conversational").reply


def test_the_real_words_of_such_a_name_still_name_the_character():
    assert [n for _, n in find_mentions(["Ada and Bram", "Rook"], "Bram, are you coming?")] == ["Ada and Bram"]
    assert [n for _, n in find_mentions(["The Man from Saltmere"], "Ask the one from Saltmere.")] == ["The Man from Saltmere"]
    assert [n for _, n in find_mentions(["Ada and Bram"], "Ada and Bram waved from the dock.")] == ["Ada and Bram"]
    assert narrates("Ada and Bram", "Ada and Bram waved from the dock.")


# --- the casting decision --------------------------------------------------------
def test_a_named_character_answers():
    c = decide(scene(("Dana", "Rook, are you open this morning?", False)), NAMES, respond="addressed")
    assert (c.reply, c.lead, c.cast) == (True, "Rook", ["Rook"])


def test_nobody_named_nobody_answers_when_only_addressed():
    assert not decide(scene(("Dana", "The fog rolls in.", False)), NAMES, respond="addressed").reply


def test_an_exchange_continues_without_the_name():
    history = scene(("Dana", "Wren, are you in?", False), ("Wren", '"Come up."', True), ("Dana", "I climb the stairs.", False))
    c = decide(history, NAMES, respond="conversational")
    assert (c.reply, c.lead) == (True, "Wren")


def test_a_bystander_does_not_continue_someone_elses_exchange():
    history = scene(("Dana", "Wren, are you in?", False), ("Wren", '"Come up."', True), ("Sam", "Nice weather.", False))
    assert not decide(history, NAMES, respond="conversational").reply


def test_a_character_a_person_posts_as_is_off_limits():
    history = scene(("Rook", "I am at my bench.", False), ("Dana", "Rook, are you open?", False))
    assert "Rook" not in decide(history, NAMES, respond="always").cast


def test_the_bot_does_not_take_a_character_the_person_is_writing():
    c = decide(scene(("Dana", "Rook walks down to the harbour and looks for a boat.", False)), NAMES, respond="always")
    assert c.reply and c.lead == "" and c.cast == [], "the model is left to choose someone else"
    assert c.written == {"Rook": "Dana"} and "Rook" in c.players


def test_written_character_and_addressed_character_in_one_message():
    c = decide(scene(("Dana", 'Rook walks up the steps. "Wren, are you in?"', False)), NAMES, respond="addressed")
    assert c.lead == "Wren" and "Rook" in c.written


def test_a_character_stays_the_persons_for_the_rest_of_the_scene():
    history = scene(("Dana", "Rook unlocks the shop.", False), ("Narrator", "The street is quiet.", True),
                    ("Dana", "A customer asks Rook for a key.", False))
    assert "Rook" not in decide(history, NAMES, respond="always").cast


def test_a_remark_does_not_take_over_a_character_the_bot_is_voicing():
    history = scene(("Dana", "Wren, are you in?", False), ("Wren", '"Come up."', True), ("Dana", "Wren looks tired today.", False))
    c = decide(history, NAMES, respond="conversational")
    assert c.lead == "Wren" and c.written == {}


def test_a_pinned_character_is_the_bots_whatever_is_written():
    c = decide(scene(("Dana", "Rook walks to the door.", False)), NAMES, respond="always", pinned="Rook")
    assert c.lead == "Rook"


def test_replies_off_means_off():
    assert not decide(scene(("Dana", "Rook, hello?", False)), NAMES, respond="off").reply


def test_a_merged_name_reaches_the_kept_character():
    c = decide(scene(("Dana", "Alternate-Keeper, are you in?", False)), NAMES, respond="addressed", also={"Alternate-Keeper": "Wren"})
    assert c.lead == "Wren"


# --- what the model is told -------------------------------------------------------
def test_the_prompt_names_players_and_gives_their_notes_for_reference_only():
    prompt = build_system_prompt({}, ["Dana", "Rook"], played={"Rook": "# Rook\n\n## Canon notes\n\n- Rook is a locksmith."})
    assert "Dana, Rook are played by people" in prompt
    assert "for reference only" in prompt and "Rook is a locksmith." in prompt


def test_the_prompt_says_what_else_a_character_is_called():
    prompt = build_system_prompt({"Wren": "# Wren\n\n- keeps the light"}, [], also_known={"Wren": ["Alternate-Keeper"]})
    assert "Also goes by: Alternate-Keeper" in prompt


# --- characters kept for the players ---------------------------------------------
def test_a_reserved_character_is_never_the_bots():
    history = scene(("Dana", "Wren, is the lamp lit?", False))
    casting = decide(history, NAMES, reserved=["Wren"])
    assert not casting.reply, "naming a reserved character calls for no reply"
    both = decide(scene(("Dana", "Wren and Rook, is the lamp lit?", False)), NAMES, reserved=["Wren"])
    assert both.reply and both.lead == "Rook" and "Wren" not in both.cast and "Wren" in both.players


def test_reserving_outranks_a_pin_and_an_earlier_voice():
    history = scene(("Dana", "Wren, is the lamp lit?", False), ("Wren", "It is.", True), ("Dana", "Good. And the oil?", False))
    assert decide(history, NAMES).lead == "Wren"
    held = decide(history, NAMES, reserved=["Wren"], pinned="Wren")
    assert held.lead == "" and "Wren" not in held.cast


def test_reserving_reaches_a_characters_other_names_but_not_a_longer_named_version():
    also = {"Keeper": "Wren"}
    assert not decide(scene(("Dana", "Keeper, are you in?", False)), NAMES, also=also, reserved=["Wren"]).reply
    names = ["Ada", "Robo-Ada"]
    assert decide(scene(("Dana", "Robo-Ada, report.", False)), names, reserved=["Ada"]).lead == "Robo-Ada"


def test_a_character_the_bots_own_post_brought_in_joins_the_cast():
    history = scene(("Dana", "Wren, who is at the door?", False),
                    ("Wren", "Wren opens it. Moss stands outside, soaked through.", True),
                    ("Dana", "I step back to let them in.", False))
    casting = decide(history, ["Wren", "Moss", "Tarn"])
    assert casting.lead == "Wren" and casting.cast == ["Wren", "Moss"], "Moss has notes to be played from; Tarn is not here"
    # What the players named comes first when there is not room for everyone.
    crowded = scene(("Dana", "Wren, have you seen Tarn?", False), ("Wren", "Not since Moss left.", True), ("Dana", "Hm.", False))
    assert decide(crowded, ["Wren", "Moss", "Tarn"], max_cast=2).cast == ["Wren", "Tarn"]
    # A character a person is writing stays theirs, whatever the bot's post said of them.
    theirs = scene(("Dana", "Moss walks up to the lighthouse. \"Wren?\"", False), ("Wren", "Wren waves Moss in.", True),
                   ("Dana", "Moss shakes off the rain.", False))
    assert "Moss" not in decide(theirs, ["Wren", "Moss"]).cast
