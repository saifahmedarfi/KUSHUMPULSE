import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("KUSHUM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KUSHUM_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("KUSHUM_STATE_DIR", str(tmp_path / "state"))
    yield tmp_path


@pytest.fixture
def store(isolated):
    from kushum import db
    return db.Store(isolated / "data" / "test.db")


@pytest.fixture
def cfg():
    from kushum import config
    c = config.validate({})
    c["quiet_hours"]["enabled"] = False
    c["night"]["enabled"] = False
    c["reminders"]["daily_enabled"] = False
    c["reminders"]["auto_detect_activity"] = False
    return c
