"""The summary of corrections: read from the bot's own records, counted, and put to a model in batches."""
import importlib.util
import json
from types import SimpleNamespace

from conftest import ROOT
from rp import summary

RECORD = """## 2026-12-01 09:00:00 | Wren | try 1 at this reply | #harbour
- Model: fake-model | style: loose | length: auto
- Changes: the same speaker; 40 words before, 12 after; 80% of the words in the new one were not in the old.

### Before it
**Dana:** Wren, is the lamp lit?

### Replaced
*She talks for a very long time about the lamp.*

### Written instead
"It is lit."

## 2026-12-02 10:00:00 | Rook | try 2 at this reply | #harbour
- Model: fake-model | style: strict | length: short | autoplay, the player's side
- Changes: the speaker changed from Wren to Rook; 10 words before, 9 after; 50% of the words in the new one were not in the old.
- Notes: The notes on Wren changed after the replaced try was written and before this one. This may have been a notes issue, not a writing one.

### Before it
**Dana:** ## not a heading of the record
**Wren (the bot):** Hm.

### Replaced
Wren says she is a baker.

### Written instead
Rook shrugs.

## 2026-12-02 11:00:00 | Wren | try 1 at this reply | a direct message
- Model: other-model | style: loose | length: auto
- Changes: the same speaker; 5 words before, 6 after; 20% of the words in the new one were not in the old.

(The words are not recorded: this was someone's private scene.)

"""


def on_file(docs):
    (docs.root / "output").mkdir(exist_ok=True)
    (docs.root / "output" / "rp_regenerated.md").write_text(RECORD, encoding="utf-8")
    state = docs.root / "state"
    checks = [
        {"file": "characters/wren.md", "section": "Canon notes", "fact": "Wren keeps the lighthouse.", "verdict": "right", "at": "2026-12-01 09:00"},
        {"file": "characters/wren.md", "section": "Observed", "fact": "Wren believes.", "verdict": "incomplete", "at": "2026-12-02 09:00",
         "now": "Wren believes the old lamp is haunted."},
        {"file": "characters/rook-the-elder.md", "section": "Observed", "fact": "Rook is a baker.", "verdict": "wrong", "at": "2026-12-02 09:05"},
        {"file": "species/marsh-hound.md", "section": "Canon notes", "fact": "Moss is lame.", "verdict": "misfiled", "at": "2026-12-02 09:06"},
        {"file": "characters/wren.md", "section": "Observed", "fact": "Wren hums.", "verdict": "unsure", "at": "2026-12-02 09:07"},
    ]
    (state / "checks.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in checks[1:]), encoding="utf-8")
    (state / "checks-2026-12-01-100000.jsonl").write_text(json.dumps(checks[0]) + "\n", encoding="utf-8")
    removed = [
        {"file": "characters/rook-the-elder.md", "section": "Observed", "fact": "Rook is a baker.", "reason": "found wrong in a check"},
        {"file": "characters/wren.md", "section": "Observed", "fact": "(restricted) Wren owes.", "reason": "reworded as: (restricted) Wren owes the chandler."},
        {"file": "characters/wren.md", "section": "Observed", "fact": "Wren likes soup.", "reason": ""},
    ]
    (state / "rejected.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in removed), encoding="utf-8")


def test_the_record_of_replies_written_again_is_read_back(docs):
    on_file(docs)
    first, second, private = summary.read_redos(docs.root)
    assert (first.day, first.speaker, first.attempt, first.where, first.model, first.style) == (
        "2026-12-01", "Wren", 1, "#harbour", "fake-model", "loose")
    assert first.before == "**Dana:** Wren, is the lamp lit?" and first.instead == '"It is lit."' and not first.notes
    assert second.speaker_changed and second.autoplay and second.attempt == 2 and len(second.notes) == 1
    assert second.before.splitlines()[0] == "**Dana:** ## not a heading of the record", "a line of the scene is not an entry"
    assert second.replaced == "Wren says she is a baker." and second.instead == "Rook shrugs."
    assert private.where == "a direct message" and not private.replaced and not private.before
    assert [redo.day for redo in summary.read_redos(docs.root, "2026-12-02")] == ["2026-12-02", "2026-12-02"]
    assert summary.read_redos(docs.root / "nowhere") == []


def test_the_figures_count_without_quoting_anyone(docs):
    on_file(docs)
    text = summary.figures(summary.read_redos(docs.root), summary.read_checks(docs.root), summary.read_removed(docs.root))
    assert "- 3 in all, between 2026-12-01 and 2026-12-02." in text
    assert "Asked for more than once at the same reply: 1 of 3 (33%). The most tries at one reply: 2." in text
    assert "The speaker changed on the new try: 1 of 3 (33%)." in text and "may have been at fault: 1 of 3 (33%)." in text
    assert "By who was speaking: Wren (2), Rook (1)." in text and "By model: fake-model (2), other-model (1)." in text
    assert "In autoplay: 1 of 3 (33%)." in text and "With their words on record (not someone's private scene): 2 of 3 (67%)." in text
    assert "- 4 verdicts, and 1 left undecided." in text, "every round of checking is counted"
    assert "Right: 1. Wrong: 1. On the wrong sheet: 1. Incomplete: 1, of which 1 were completed by hand." in text
    assert "Not right: 3 of 4 (75%)." in text and "rook the elder (1)" in text
    assert "- 3 in all: removed in a check (1), reworded (1), removed (1)." in text
    for words in ("lamp lit", "baker", "soup", "haunted"):
        assert words not in text, words
    assert "None on record." in summary.figures([], [], []) and "No verdicts on record." in summary.figures([], [], [])
    assert "- 3 verdicts" in summary.figures([], summary.read_checks(docs.root, "2026-12-02")[:3], [])


def test_what_a_model_is_sent_and_what_can_be_left_out(docs):
    on_file(docs)
    redos = summary.read_redos(docs.root)
    items = summary.redo_items(redos)
    assert len(items) == 2, "a private scene has no words to send"
    assert items[0].startswith("[Wren, try 1; the same speaker;") and "Before it:\n**Dana:** Wren, is the lamp lit?" in items[0]
    assert "the notes may have been at fault" in items[1]
    bare = summary.redo_items(redos, context=False)
    assert all("Dana" not in item and "Replaced:" in item and "Written instead:" in item for item in bare)

    notes = summary.note_items(summary.read_checks(docs.root), summary.read_removed(docs.root))
    assert notes[0] == "[incomplete; on the sheet of wren]\nWren believes.\nCompleted as: Wren believes the old lamp is haunted."
    assert sum("Rook is a baker." in note for note in notes) == 1, "a note checked and removed is one item"
    assert "[reworded; on the sheet of wren]\nWren owes.\nReworded as: (restricted) Wren owes the chandler." in notes
    assert "[removed; on the sheet of wren]\nWren likes soup." in notes and not any("keeps the lighthouse" in note for note in notes)


def test_many_items_are_read_in_batches_and_the_findings_combined():
    items = [f"note {n} " + "x" * 300 for n in range(10)]
    pieces = summary.batches(items, chars=1000)
    assert len(pieces) == 4 and pieces[0].startswith("Item 1\nnote 0") and "Item 10\n" in pieces[-1]
    asked = []

    def put(instructions, text):
        asked.append((instructions, text))
        return f"finding {len(asked)}"

    assert summary.written(items, "Look for faults.", put, chars=1000) == "finding 5"
    assert [instructions for instructions, _ in asked] == ["Look for faults."] * 4 + [summary.MERGE_INSTRUCTIONS]
    assert "Batch 1\nfinding 1" in asked[-1][1] and "Batch 4\nfinding 4" in asked[-1][1]
    asked.clear()
    assert summary.written(items[:2], "Look.", put, chars=1000) == "finding 1", "one batch needs no combining"
    assert summary.written([], "Look.", put) == "" and len(asked) == 1


def test_where_the_records_may_be_sent():
    for url in ("http://127.0.0.1:8177", "http://localhost:8080", "http://192.168.1.50:8080", "http://10.0.0.4"):
        assert summary.is_local(url), url
    for url in ("https://api.deepseek.com", "https://gpu.example.test:8080", "http://8.8.8.8"):
        assert not summary.is_local(url), url
    assert summary.refused("https://api.openai.com/v1") and not summary.refused("https://api.deepseek.com")


def run_tool(monkeypatch, docs, *args):
    spec = importlib.util.spec_from_file_location("summarize_corrections", ROOT / "tools" / "summarize_corrections.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "load_settings", lambda: SimpleNamespace(paths=SimpleNamespace(docs_dir=str(docs.root)), llama=SimpleNamespace(port=8177)))
    monkeypatch.setattr(tool, "_key", lambda: "")
    sent = []

    def ask(url, model, instructions, text, key=""):
        sent.append((url, model, text))
        return "It talks too long."

    monkeypatch.setattr(tool.summary, "ask", ask)
    return tool.main(list(args)), sent


def test_the_tool_counts_by_default_and_asks_a_model_only_when_told(docs, monkeypatch, capsys):
    on_file(docs)
    out = docs.root / "output" / "corrections-summary.md"
    code, sent = run_tool(monkeypatch, docs)
    assert code == 0 and sent == [] and "## Replies written again" in out.read_text(encoding="utf-8")
    assert "3 replies written again, 5 verdicts on notes, 3 notes removed or reworded." in capsys.readouterr().out

    code, sent = run_tool(monkeypatch, docs, "--write")
    text = out.read_text(encoding="utf-8")
    assert code == 0 and [url for url, _, _ in sent] == ["http://127.0.0.1:8177"] * 2, "the bot's own server, on this machine"
    assert "## What was wrong with the replies that were replaced" in text and "It talks too long." in text
    assert "## What kinds of mistake the notes have" in text and "Check it against the records." in text

    # A machine that is not the owner's has to be asked for, and one service is never used.
    code, sent = run_tool(monkeypatch, docs, "--write", "--url", "https://gpu.example.test")
    assert code == 2 and sent == [] and "--send-outside" in capsys.readouterr().out
    code, sent = run_tool(monkeypatch, docs, "--write", "--url", "https://api.openai.com", "--send-outside")
    assert code == 2 and sent == []
    code, sent = run_tool(monkeypatch, docs, "--write", "--url", "https://gpu.example.test", "--model", "big", "--send-outside", "--no-context")
    assert code == 0 and sent[0][1] == "big" and "Dana" not in sent[0][2] and "Replaced:" in sent[0][2]
