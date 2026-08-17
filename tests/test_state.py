import json

from kd.state import CollapseState, default_state_path


def test_missing_file_starts_empty(tmp_path):
    state = CollapseState(tmp_path / "absent.json")
    assert not state.is_collapsed("api", "ctx")


def test_broken_json_is_ignored_instead_of_crashing(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json at all")
    assert not CollapseState(path).is_collapsed("api", "ctx")


def test_structurally_invalid_entries_are_discarded(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"collapsed": {"api": [{"bad": "value"}, "ctx"], "x": "nope"}}))
    state = CollapseState(path)

    assert state.is_collapsed("api", "ctx")
    assert not state.is_collapsed("x", "ctx")


def test_collapse_round_trips_per_namespace(tmp_path):
    path = tmp_path / "state.json"
    state = CollapseState(path)
    state.set_collapsed("api", "ctx-a", True)
    state.set_collapsed("billing", "ctx-b", True)
    state.set_collapsed("api", "ctx-a", False)
    state.set_collapsed("api", "ctx-c", True)

    reloaded = CollapseState(path)
    assert reloaded.is_collapsed("api", "ctx-c")
    assert reloaded.is_collapsed("billing", "ctx-b")
    assert not reloaded.is_collapsed("api", "ctx-a")
    assert not list(path.parent.glob("*.tmp")), "the atomic write leaves no scratch file"


def test_default_path_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_state_path() == tmp_path / "kd" / "state.json"
