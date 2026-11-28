"""Shared set-up for the tests.

Everything here runs on made-up names and notes in a temporary folder. No
test reads a real docs folder, connects to Discord, or needs the model,
except the ones in test_model.py, which are skipped unless a model server
is running.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
# The cogs read these when they are imported. Any numbers will do.
os.environ.setdefault("DEV_ID", "1")
os.environ.setdefault("GUILD_ID", "7")

from rp.collate import render_sheet  # noqa: E402
from rp.docs import DocsStore, slugify  # noqa: E402
from settings import _namespace  # noqa: E402


def run(coroutine):
    """Run a coroutine to completion. The tests are plain functions."""
    return asyncio.run(coroutine)


def default_settings() -> SimpleNamespace:
    """The committed defaults only, so a machine's own settings cannot change a result."""
    with open(ROOT / "settings.toml", "rb") as fh:
        return _namespace(tomllib.load(fh))


@pytest.fixture
def settings() -> SimpleNamespace:
    return default_settings()


@pytest.fixture
def docs(tmp_path) -> DocsStore:
    return DocsStore(tmp_path)


@pytest.fixture
def sheet(docs):
    """Write a character sheet: sheet("Wren", **{"Canon notes": "- ..."})."""

    def write(name: str, folder: str = "characters", **sections: str) -> Path:
        path = docs.root / folder / f"{slugify(name)}.md"
        path.write_text(render_sheet(name, sections), encoding="utf-8")
        return path

    return write


@pytest.fixture
def collator_cfg() -> SimpleNamespace:
    return SimpleNamespace(ignore_name_tags=True, consolidate_above=60, max_tokens=500)
