import json

from kd.state import UiState, default_state_path


def test_missing_file_starts_empty(tmp_path):
    state = UiState(tmp_path / "absent.json")
    assert not state.is_collapsed("api", "ctx")


def test_broken_json_is_ignored_instead_of_crashing(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json at all")
    assert not UiState(path).is_collapsed("api", "ctx")


def test_structurally_invalid_entries_are_discarded(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"collapsed": {"api": [{"bad": "value"}, "ctx"], "x": "nope"}}))
    state = UiState(path)

    assert state.is_collapsed("api", "ctx")
    assert not state.is_collapsed("x", "ctx")


def test_collapse_round_trips_per_namespace(tmp_path):
    path = tmp_path / "state.json"
    state = UiState(path)
    state.set_collapsed("api", "ctx-a", True)
    state.set_collapsed("billing", "ctx-b", True)
    state.set_collapsed("api", "ctx-a", False)
    state.set_collapsed("api", "ctx-c", True)

    reloaded = UiState(path)
    assert reloaded.is_collapsed("api", "ctx-c")
    assert reloaded.is_collapsed("billing", "ctx-b")
    assert not reloaded.is_collapsed("api", "ctx-a")
    assert not list(path.parent.glob("*.tmp")), "the atomic write leaves no scratch file"


def test_default_path_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_state_path() == tmp_path / "kd" / "state.json"


def test_theme_and_interval_round_trip(tmp_path):
    path = tmp_path / "state.json"
    state = UiState(path, known_intervals=(0, 30), known_themes=("plain", "cyberpunk"))
    state.set_theme("cyberpunk")
    state.set_refresh_interval(0)

    reloaded = UiState(path, known_intervals=(0, 30), known_themes=("plain", "cyberpunk"))
    assert reloaded.theme == "cyberpunk"
    assert reloaded.refresh_interval == 0


def test_unknown_theme_or_interval_falls_back_to_the_default(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"theme": "bogus", "refresh_interval": 7, "collapsed": {}}))
    state = UiState(
        path,
        default_interval=30,
        default_theme="plain",
        known_intervals=(0, 30),
        known_themes=("plain",),
    )

    assert state.theme == "plain"
    assert state.refresh_interval == 30

    state.set_theme("nonsense")
    state.set_refresh_interval(11)
    assert state.theme == "plain"
    assert state.refresh_interval == 30


def test_a_legacy_file_keeps_its_folds_and_gains_the_new_defaults(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"collapsed": {"api": ["ctx-a"]}}))
    state = UiState(path, default_interval=30, default_theme="plain")

    assert state.is_collapsed("api", "ctx-a")
    assert state.theme == "plain"
    assert state.refresh_interval == 30

    state.set_collapsed("api", "ctx-b", True)
    written = json.loads(path.read_text())
    assert written["theme"] == "plain"
    assert written["refresh_interval"] == 30
    assert written["collapsed"]["api"] == ["ctx-a", "ctx-b"]


def test_a_file_that_is_not_even_valid_utf8_is_ignored(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(b"\xff\xfe\x00garbage")

    state = UiState(path, default_theme="plain", default_interval=30)
    assert state.theme == "plain"
    assert state.refresh_interval == 30


def test_an_invalid_default_is_replaced_by_a_known_one(tmp_path):
    state = UiState(
        tmp_path / "state.json",
        default_interval=7,
        default_theme="nonsense",
        known_intervals=(0, 30),
        known_themes=("plain", "nord"),
    )
    assert state.refresh_interval == 0
    assert state.theme == "plain"


def test_a_concurrent_instance_does_not_lose_the_other_ones_folds(tmp_path):
    path = tmp_path / "state.json"
    first = UiState(path)
    second = UiState(path)

    first.set_collapsed("api", "ctx-a", True)
    second.set_collapsed("billing", "ctx-b", True)

    written = json.loads(path.read_text())
    assert written["collapsed"] == {"api": ["ctx-a"], "billing": ["ctx-b"]}


def test_context_order_is_global_and_survives_a_restart(tmp_path):
    path = tmp_path / "state.json"
    state = UiState(path)
    state.known_contexts(["ctx-b", "ctx-a", "ctx-c"])
    assert state.ordered(["ctx-c", "ctx-a"]) == ("ctx-a", "ctx-c")

    state.swap_contexts("ctx-a", "ctx-c")
    assert state.ordered(["ctx-a", "ctx-b", "ctx-c"]) == ("ctx-c", "ctx-b", "ctx-a")

    assert UiState(path).ordered(["ctx-a", "ctx-c"]) == ("ctx-c", "ctx-a")


def test_reordering_two_contexts_leaves_the_others_where_they_were(tmp_path):
    state = UiState(tmp_path / "state.json")
    state.known_contexts(["a", "b", "c", "d"])

    state.swap_contexts("b", "d")
    assert state.context_order == ("a", "d", "c", "b")


def test_contexts_nobody_ordered_yet_come_last(tmp_path):
    state = UiState(tmp_path / "state.json")
    state.known_contexts(["b", "a"])
    state.swap_contexts("a", "b")

    assert state.ordered(["a", "b", "zz-new"]) == ("b", "a", "zz-new")
