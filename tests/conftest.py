import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("DEBRIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEBRIS_CONFIG", str(ROOT / "config.example.yaml"))
    from debris_leads.config import load_config
    load_config.cache_clear()
    yield tmp_path
    load_config.cache_clear()


@pytest.fixture
def cfg():
    from debris_leads.config import load_config
    return load_config()
