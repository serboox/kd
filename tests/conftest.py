import pytest

from kd.state import UiState

PROD = "gke_acme_europe-west4_ams-prod-gcp"
QA = "gke_acme_europe-west4_ams-qa-gcp"


@pytest.fixture
def state(tmp_path):
    return UiState(tmp_path / "state.json")


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Never let a test read or write the real ~/.config/kd/state.json."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return tmp_path
