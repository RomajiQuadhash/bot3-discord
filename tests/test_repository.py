"""Guards on the repository itself: nothing private in it, and the guides match the code.

The bot's notes, logs and settings for a real server live outside the
repository. These checks catch the slip that is easy to make anyway: an
example in a comment or a guide that came from the real server.
"""
import importlib
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUIDES = ("README.md", "COMMANDS.md", "OPERATIONS.md", "DEVELOPMENT.md")


def tracked_text_files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / name for name in listed if (ROOT / name).suffix not in (".png", ".jpg", ".gif", ".ico")]


def test_no_discord_ids_are_tracked():
    """A Discord ID is a number of 17 digits or more. None belongs in a tracked file."""
    found = []
    for path in tracked_text_files():
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if re.search(r"(?<!\d)\d{17,}(?!\d)", line):
                found.append(f"{path.relative_to(ROOT)}:{number}")
    assert not found, found


def test_private_files_are_ignored_and_not_tracked():
    tracked = {path.relative_to(ROOT).as_posix() for path in tracked_text_files()}
    assert ".env" not in tracked and "settings.local.toml" not in tracked
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", "*.local.toml", "data/", "logs/", "*.jsonl", "output/"):
        assert pattern in ignore, pattern


def test_no_word_from_the_local_list_is_tracked():
    """Words that must stay out of the repository, such as names from the real server.

    The list is a file on this machine only (tests/private_words.local.txt,
    one word or phrase per line, ignored by git), so the words themselves are
    never committed. Without the file there is nothing to check.
    """
    words_file = ROOT / "tests" / "private_words.local.txt"
    if not words_file.exists():
        pytest.skip("no local list of private words on this machine")
    words = [w.strip() for w in words_file.read_text(encoding="utf-8").splitlines() if w.strip() and not w.startswith("#")]
    pattern = re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(w) for w in words) + r")(?![A-Za-z])", re.IGNORECASE)
    found = []
    for path in tracked_text_files():
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pattern.search(line):
                found.append(f"{path.relative_to(ROOT)}:{number}")
    assert not found, found


def test_every_command_in_the_code_is_in_the_commands_guide():
    guide = (ROOT / "COMMANDS.md").read_text(encoding="utf-8")
    missing = []
    for path in sorted((ROOT / "src" / "cogs").glob("*.py")):
        module = importlib.import_module(f"cogs.{path.stem}")
        for cls in vars(module).values():
            commands = getattr(cls, "__cog_app_commands__", None)
            if not commands or getattr(cls, "__module__", "") != module.__name__:
                continue
            group = getattr(cls, "__cog_group_name__", None) if getattr(cls, "__cog_is_app_commands_group__", False) else None
            for command in commands:
                name = f"/{group} {command.name}" if group else f"/{command.name}"
                if f"`{name}" not in guide:
                    missing.append(name)
    assert not missing, missing


def test_links_between_the_guides_lead_somewhere():
    def anchors(text: str) -> set[str]:
        return {re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-") for heading in re.findall(r"^#+ (.+)$", text, re.M)}

    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in GUIDES}
    broken = []
    for name, text in texts.items():
        for target, anchor in re.findall(r"\]\(([A-Z]*\.?m?d?)(#[^)]+)?\)", text):
            target = target or name
            if target not in texts:
                continue
            if anchor and anchor[1:] not in anchors(texts[target]):
                broken.append(f"{name} -> {target}{anchor}")
    assert not broken, broken


def test_the_files_the_developer_guide_names_exist():
    text = (ROOT / "DEVELOPMENT.md").read_text(encoding="utf-8")
    paths = set(re.findall(r"`((?:src/|bench/|cogs/|rp/|services/|tests/)[\w/.-]+\.(?:py|json))`", text))
    missing = [p for p in sorted(paths) if not any((ROOT / base / p).exists() for base in ("", "src"))]
    assert not missing, missing
