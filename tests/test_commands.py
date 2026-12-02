"""The other commands, against stand-ins: /discuss, /correct, sharing, /version, /status, /help."""
import json
import time
from types import SimpleNamespace

import cogs.correct as correct_cog
import cogs.discuss as discuss_cog
import cogs.help as help_cog
import cogs.reveal as reveal_cog
import cogs.version as version_cog
import sharing
from conftest import run
from rp import correct, notes, status, versions
from rp.collate import CANON_NOTES, OBSERVED
from standins import MEMBER, OWNER, Channel, Interaction, Model, make_bot


def cog_of(cls, bot, docs, **extra):
    cog = cls.__new__(cls)
    cog.bot, cog.docs = bot, docs
    cog.logger = SimpleNamespace(info=lambda *a: None, exception=lambda *a: (_ for _ in ()).throw(AssertionError(a)))
    for name, value in extra.items():
        setattr(cog, name, value)
    return cog


def test_discuss_answers_privately_and_logs_the_answer_but_not_the_question(docs, sheet):
    async def go():
        sheet("Wren", **{CANON_NOTES: "- Wren holds the only key to the lamp room."})
        bot = make_bot(docs)
        bot.llm = Model("Wren holds the only key to the lamp room.")
        cog = cog_of(discuss_cog.Discuss, bot, docs, cfg=bot.settings.discuss)
        i = Interaction(Channel(1))
        await discuss_cog.Discuss.discuss.callback(cog, i, question="  Who holds the key   to the lamp? ")
        assert i.private and i.text.startswith("**Q:** Who holds the key to the lamp?\nWren holds the only key")
        assert "From the bot's notes on: Wren" in i.text and i.view is not None
        assert bot.llm.params[-1].temperature == bot.settings.discuss.temperature
        out = (docs.root / "output" / "rp_output.md").read_text(encoding="utf-8")
        assert "only key" in out and "Who holds" not in out
        assert correct.last(bot, MEMBER).notes[0].text == "Wren holds the only key to the lamp room."
    run(go())


def test_discuss_can_be_limited_to_moderators(docs):
    async def go():
        bot = make_bot(docs)
        cfg = SimpleNamespace(**{**vars(bot.settings.discuss), "who": "moderators"})
        i = Interaction(Channel(1))
        await discuss_cog.Discuss.discuss.callback(cog_of(discuss_cog.Discuss, bot, docs, cfg=cfg), i, question="anything")
        assert i.text == "-# You do not have permission to do that." and bot.llm.prompts == []
    run(go())


def test_correct_proposes_first_and_changes_nothing_until_applied(docs, sheet):
    async def go():
        wren = sheet("Wren", **{CANON_NOTES: "- Wren holds the only key to the lamp room.\n- Wren distrusts the guild.\n- Wren rows well.",
                                OBSERVED: "- Wren is afraid of deep water."})
        bot = make_bot(docs)
        found_notes = [correct.Note("Wren", "characters/wren.md", s, t) for s, t in notes.numbered(wren)]
        correct.remember(bot, MEMBER, correct.Discussion("q", "a", found_notes, ["Wren"]))
        bot.llm = Model(json.dumps({"changes": [{"note": 1, "action": "reword", "text": "Wren and Rook each hold a key to the lamp room."}],
                                    "add": []}))
        cog = cog_of(correct_cog.Correct, bot, docs)

        refused = Interaction(Channel(1))
        await correct_cog.Correct.correct.callback(cog, refused, correction="Rook has a key too.")
        assert "Manage Messages" in refused.text

        i = Interaction(Channel(1), moderator=True)
        await correct_cog.Correct.correct.callback(cog, i, correction="Rook has a key too.")
        assert i.text.startswith("**Proposed changes to the notes.**") and bot.llm.params[-1].json_schema
        assert [b.label for b in i.view.children] == ["Apply", "Cancel"]
        assert "Wren holds the only key to the lamp room." in wren.read_text(encoding="utf-8")

        press = Interaction(Channel(1), moderator=True)
        await i.view.apply.callback(press)
        assert press.edits[0]["content"].startswith("**Applied 1 change(s).**")
        assert "Wren and Rook each hold a key" in wren.read_text(encoding="utf-8")
    run(go())


def test_correct_needs_a_discussion_to_correct(docs):
    async def go():
        bot = make_bot(docs)
        i = Interaction(Channel(1), moderator=True)
        await correct_cog.Correct.correct.callback(cog_of(correct_cog.Correct, bot, docs), i, correction="x")
        assert "`/discuss` first" in i.text
    run(go())


# --- sharing ----------------------------------------------------------------------------
def test_the_share_button_needs_no_memory(docs):
    async def go():
        view = sharing.share_view("/discuss")
        button = view.children[0]
        assert view.timeout is None and button.custom_id == "share|/discuss"
        channel = Channel(1)
        press = Interaction(channel)
        press.message = SimpleNamespace(content="**Q:** q\nAn answer.", attachments=[])
        # As after a restart: the button is rebuilt from its ID alone.
        item = await sharing.ShareButton.from_custom_id(press, None, {"source": "/discuss"})
        await item.callback(press)
        assert press.edits == [{"view": None}]
        assert channel.sent == ["-# Shared by Dana from /discuss\n**Q:** q\nAn answer."]
    run(go())


def test_a_shared_answer_always_opens_with_small_print():
    long_answer = sharing.Private("\n".join(f"line {n} " + "x" * 60 for n in range(45)), "/notes show Rook")
    chunks = sharing.public_chunks("Dana", long_answer)
    assert len(chunks) == 2 and all(chunk.startswith("-# ") and len(chunk) <= 2000 for chunk in chunks)


def test_reveal_posts_the_last_private_answer(docs):
    async def go():
        bot = make_bot(docs)
        cog = cog_of(reveal_cog.Reveal, bot, docs)
        nothing = Interaction(Channel(1))
        await reveal_cog.Reveal.reveal.callback(cog, nothing)
        assert nothing.private and "no private answer" in nothing.text
        sharing.remember(bot, MEMBER, "An answer.", "/version")
        i = Interaction(Channel(1))
        await reveal_cog.Reveal.reveal.callback(cog, i)
        assert i.private is False and i.text == "-# Shared by Dana from /version\nAn answer."
    run(go())


def test_help_fits_in_one_message(docs):
    async def go():
        bot = make_bot(docs)
        i = Interaction(Channel(1))
        await help_cog.Help.show_help.callback(help_cog.Help(bot), i)
        assert i.private and len(i.text) < 2000 and "<http" in i.text
        for command in ("/rp start", "/discuss", "/help topic:"):
            assert command in i.text
    run(go())


# --- what has been committed since the version -------------------------------------------------
def test_the_commits_since_a_version_are_counted_from_the_commit_it_was_recorded_on(tmp_path):
    import subprocess

    from rp import gitlog

    def git(*args, where=tmp_path / "work"):
        subprocess.run(["git", "-C", str(where), "-c", "user.name=Test", "-c", "user.email=test@example.test",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(subject):
        git("commit", "--allow-empty", "-m", subject)

    (tmp_path / "work").mkdir()
    subprocess.run(["git", "init", "--bare", "-q", str(tmp_path / "remote.git")], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    commit("first")
    recorded = gitlog.head(tmp_path / "work")
    assert len(recorded) == 40 and gitlog.since(tmp_path / "work", recorded).commits == 0

    commit("feat: one thing")
    commit("fix: another")
    found = gitlog.since(tmp_path / "work", recorded)
    assert found.ok and found.commits == 2 and found.subjects == ["fix: another", "feat: one thing"]
    assert found.pushed is None and not found.by_date, "no upstream yet"

    git("remote", "add", "origin", str(tmp_path / "remote.git"))
    git("push", "-q", "-u", "origin", "main")
    commit("feat: not pushed yet")
    found = gitlog.since(tmp_path / "work", recorded)
    assert (found.commits, found.pushed) == (3, 2)
    assert len(gitlog.since(tmp_path / "work", recorded, show=1).subjects) == 1

    # A version from before commits were kept: counted from the start of its day.
    old = gitlog.since(tmp_path / "work", "", "2000-01-01")
    assert old.ok and old.by_date and old.commits == 4
    assert gitlog.since(tmp_path / "work", "0" * 40, "2000-01-01").by_date, "a commit this checkout does not have"
    assert not gitlog.since(tmp_path / "work").ok and not gitlog.since(tmp_path / "nowhere", recorded).ok
    assert gitlog.head(tmp_path / "nowhere") == ""


def test_unversioned_says_what_was_found_in_plain_words(docs):
    from rp.gitlog import Since

    assert "nothing to count from" in versions.unversioned(None, None)
    versions.add(docs, "0.3", "Notes.", commit="abc1234def")
    entry = versions.find(docs)
    assert entry["commit"] == "abc1234def" and entry["at"].startswith(entry["added"])
    head = versions.unversioned(entry, Since(True, 0, 0))
    assert head.startswith("**Current version: 0.3**, recorded " + entry["at"] + ", on commit `abc1234`.")
    assert head.endswith("Nothing has been committed since.")
    text = versions.unversioned(entry, Since(True, 3, 2, ["fix: c", "feat: b"]))
    assert "**3 commits since.** 2 pushed, 1 not yet pushed.\n- fix: c\n- feat: b\n-# and 1 earlier." in text
    assert "**1 commit since.** All of them are pushed." in versions.unversioned(entry, Since(True, 1, 1, ["x"]))
    assert "no upstream" in versions.unversioned(entry, Since(True, 1, None, ["x"]))
    assert "git did not answer" in versions.unversioned(entry, Since())
    # Correcting a version's notes does not move the point that is counted from.
    versions.add(docs, "0.3", "Notes, corrected.", commit="ffff")
    assert versions.find(docs)["commit"] == "abc1234def"
    by_date = versions.unversioned({"version": "0.2", "notes": "", "added": "2026-11-01"}, Since(True, 2, 2, ["a", "b"], True))
    assert "recorded 2026-11-01." in by_date and "counting from the start of that day" in by_date


def test_unversioned_is_the_owners(docs, monkeypatch):
    async def go():
        from rp import gitlog
        asked = []

        def since(root, commit="", date="", show=12):
            asked.append((commit, date))
            return gitlog.Since(True, 2, 2, ["feat: b", "feat: a"])

        monkeypatch.setattr(version_cog.gitlog, "since", since)
        monkeypatch.setattr(version_cog.gitlog, "head", lambda root: "c0ffee" * 6)
        bot = make_bot(docs)
        bot.notice_channel = lambda: None
        cog = cog_of(version_cog.Version, bot, docs)
        refused = Interaction(Channel(1))
        await version_cog.Version.unversioned.callback(cog, refused)
        assert refused.private and "Only the bot's owner" in refused.text and asked == []

        none = Interaction(Channel(1), user=OWNER)
        await version_cog.Version.unversioned.callback(cog, none)
        assert "nothing to count from" in none.text and asked == []

        await version_cog.Version.add_version.callback(cog, Interaction(Channel(1), user=OWNER), number="1.0", notes="First.")
        assert versions.find(docs)["commit"] == "c0ffee" * 6, "the code a version was recorded on is kept with it"
        i = Interaction(Channel(1), user=OWNER)
        await version_cog.Version.unversioned.callback(cog, i)
        assert i.private and "on commit `c0ffeec`" in i.text and "**2 commits since.** All of them are pushed." in i.text
        assert asked == [("c0ffee" * 6, versions.find(docs)["added"])]
    run(go())


# --- versions ---------------------------------------------------------------------------
def test_versions(docs):
    assert versions.find(docs) is None
    assert versions.add(docs, " 1.0 ", "First release.") is False
    assert versions.add(docs, "v1.1", "- Notes can be undone") is False
    assert versions.find(docs)["version"] == "v1.1" and versions.find(docs, "1.1")["version"] == "v1.1"
    assert versions.add(docs, "1.0", "First release, corrected.") is True
    assert versions.find(docs)["version"] == "v1.1", "correcting an old version does not make it current"


def test_only_the_owner_adds_a_version_and_a_new_one_is_announced(docs):
    async def go():
        bot = make_bot(docs)
        status_channel = Channel(9)
        status_channel.mention = "#bot-status"
        bot.notice_channel = lambda: status_channel
        cog = cog_of(version_cog.Version, bot, docs)
        refused = Interaction(Channel(1))
        await version_cog.Version.add_version.callback(cog, refused, number="9.9", notes="mine")
        assert "Only the bot's owner" in refused.text and status_channel.sent == []
        i = Interaction(Channel(1), user=OWNER)
        await version_cog.Version.add_version.callback(cog, i, number="1.0", notes="First release.\\n- Reads the server")
        assert status_channel.sent == ["**New version: 1.0**\nFirst release.\n- Reads the server"]
        await version_cog.Version.add_version.callback(cog, Interaction(Channel(1), user=OWNER), number="1.0", notes="Corrected.")
        assert len(status_channel.sent) == 1, "a correction is not announced again"
        box = Interaction(Channel(1), user=OWNER)
        await version_cog.Version.add_version.callback(cog, box, number="1.1", notes="")
        assert box.modal is not None, "with no notes given, a box opens for several lines"
    run(go())


# --- status -----------------------------------------------------------------------------
def test_the_status_report(docs, sheet):
    sheet("Wren", **{CANON_NOTES: "- A note.\n- (restricted) Another."})
    now = time.time()
    facts = {"now": now, "started": now - 4000, "model": "model.gguf", "write_tps": 6.8, "keep_awake": True, "replying": True,
             "activity": ("Reading new messages", "Read 340 of 1200 messages.", now - 1500), "queued": ["a review of its notes"],
             "last_run_at": 0, "last_summary": "", "next_check": 100, "characters": 1, "worlds": 0, "replies": (2, "08:41"),
             "problems": (1, 0, "08:02 Reply took 52s"), "restricted": (*status.restricted_counts(docs.root), "restricted notes are left out here")}
    text = status.render(facts)
    assert "Running for 1 h 06 min" in text and "**Now:** Reading new messages, for 25 min." in text
    assert "A reply is being written" in text and "**Queued, to start after this:** a review of its notes." in text
    assert "1 character, 0 worlds" in text and "1 of 2 notes are marked" in text and "0 errors, 1 warning" in text


def test_a_job_in_hand_is_not_also_listed_as_queued(docs):
    (docs.root / "state" / "after-scan.json").write_text(json.dumps({"rebuild_canon": True, "review_notes": True}), encoding="utf-8")
    assert status.queued(docs.root, "Rebuilding its notes from the description channels") == ["a review of its notes"]
