"""Tests are hermetic: never call a live provider, whatever the developer's .env says.
(load_dotenv never overrides an existing environment variable, so this wins.) Provider paths are tested with
injected fake clients and labelled SIMULATED."""
import os

os.environ["FRAMEWISE_BEDROCK_ENABLED"] = "0"

import pytest

from framewise.flags import FLAGS


@pytest.fixture(autouse=True)
def _pin_feature_flags(monkeypatch):
    """Hermetic feature flags: every optional feature ON unless a test turns it off explicitly with
    monkeypatch.setenv. A caller's shell (e.g. ENABLE_REGRET_SWAP=0) must not change the default suite."""
    for name in FLAGS:
        monkeypatch.setenv(name, "1")
