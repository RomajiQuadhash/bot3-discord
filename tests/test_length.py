"""How long a reply is asked to be."""
from rp.length import PRESETS, plan_length


def said(words: int) -> str:
    return " ".join(["word"] * words)


def test_auto_shorter_follows_the_scene_and_comes_in_under_it():
    for theirs in (30, 60, 100, 160, 240):
        plan = plan_length("auto-shorter", [said(theirs)])
        usual = plan_length("auto", [said(theirs)])
        assert plan.target_words < theirs, "a little under the message it answers"
        assert plan.target_words <= usual.target_words, "and never over what plain auto would ask for"
        assert plan.target_words >= theirs * 0.6, "but it is not a fixed short length"
        assert f"About {plan.target_words} words." in plan.instruction and plan.mode.startswith("auto-shorter: ")
    # Not a hard cap: there is room to finish a sentence past the target.
    assert plan_length("auto-shorter", [said(100)]).max_tokens > 70 * 1.35


def test_auto_shorter_has_a_floor_a_ceiling_and_keeps_to_the_time_there_is():
    assert plan_length("auto-shorter", [said(4)]).target_words == 15
    assert plan_length("auto-shorter", [said(900)]).target_words == PRESETS["long"][0]
    assert plan_length("auto-shorter", []).target_words == PRESETS["short"][0]
    hurried = plan_length("auto-shorter", [said(200)], budget_tokens=60)
    assert hurried.target_words <= 45 and hurried.max_tokens <= 60
    # Asked to describe: more than a share of a short request.
    asked = plan_length("auto-shorter", ["Describe the harbour in detail."])
    assert asked.target_words > plan_length("auto-shorter", ["We walk down to the harbour."]).target_words - 1


def test_the_length_can_be_set_to_auto_shorter(docs, sheet):
    from conftest import run
    from standins import Channel, make_roleplay, say
    import cogs.roleplay as rpc

    async def go():
        sheet("Wren", **{"Canon notes": "- Wren keeps a lighthouse."})
        cog, model = make_roleplay(docs)
        channel = Channel(1)
        settings = docs.channel(1)
        settings.length = "auto-shorter"
        docs.save_channel(1, settings)
        await say(cog, channel, "Wren, " + said(100))
        assert "About 70 words." in model.prompts[-1][-1]["content"]
        assert "auto-shorter" in [choice.value for choice in rpc.LENGTH_CHOICES]
    run(go())
