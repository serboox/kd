import threading
from collections import Counter

import pytest
from textual.geometry import Region

from kd.app import ContextBlock, KdApp, NamespaceScreen, PodScreen, ReportScreen
from kd.kube import (
    ContextReport,
    Inventory,
    NamespaceEntry,
    group_by_image,
    summarize_pods,
)
from kd.state import UiState
from kd.theme import THEME_NAMES, palette_of

PROD = "gke_acme_europe-west4_ams-prod-gcp"
QA = "gke_acme_europe-west4_ams-qa-gcp"
OTHER = "gke_acme_us-central1_dal-prod-gcp"


def running_pod(ready=True, image="acme/app:1.42.0"):
    return {
        "kind": "Pod",
        "metadata": {"name": "p"},
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {"ready": ready, "restartCount": 0, "image": image, "state": {"running": {}}}
            ],
        },
    }


class FakeClient:
    def __init__(self):
        self.report_calls = []

    def contexts(self):
        return [PROD, QA, OTHER]

    def inventory(self, contexts):
        return Inventory(
            namespaces=(
                NamespaceEntry("api", (PROD, QA)),
                NamespaceEntry("billing", (QA,)),
            ),
            errors={},
        )

    def report(self, context, namespace):
        self.report_calls.append((context, namespace))
        pods = [running_pod(), running_pod(ready=False)]
        return ContextReport(
            context=context,
            pods=summarize_pods(pods),
            counts={"Deployment": 4, "ConfigMap": 7, "ReplicaSet": 11},
            images=group_by_image(pods),
        )


def painted_text(widget):
    """What the widget actually paints, so a zero-sized block cannot pass as rendered."""
    size = widget.outer_size
    assert size.width > 0 and size.height > 0, f"{widget} painted nothing"
    region = Region(0, 0, size.width, size.height)
    return "\n".join(strip.text for strip in widget.render_lines(region))


def control_text(widget):
    """Painted text of a composite widget, whose own canvas holds only its children."""
    parts = [painted_text(widget)]
    parts += [painted_text(child) for child in widget.walk_children() if child.outer_size.area]
    return " ".join(parts)


def option_ids(option_list):
    return [option_list.get_option_at_index(i).id for i in range(option_list.option_count)]


@pytest.mark.asyncio
async def test_namespace_picker_lists_every_namespace_with_context_count():
    app = KdApp(client=FakeClient())
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        options = app.screen.query_one("#namespaces")
        assert option_ids(options) == ["api", "billing"]
        assert "2 contexts" in str(options.get_option("api").prompt)


@pytest.mark.asyncio
async def test_typing_filters_namespaces():
    app = KdApp(client=FakeClient())
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("b", "i")
        await pilot.pause()

        options = app.screen.query_one("#namespaces")
        assert option_ids(options) == ["billing"]


@pytest.mark.asyncio
async def test_selecting_namespace_renders_one_block_per_matching_context_only():
    client = FakeClient()
    app = KdApp(client=client)
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("a", "p", "i")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert isinstance(app.screen, ReportScreen)
        assert sorted(client.report_calls) == [(PROD, "api"), (QA, "api")]

        blocks = app.screen.query(".block")
        assert "ams-prod-gcp" in painted_text(blocks[0])
        assert "ams-qa-gcp" in painted_text(blocks[1])

        rendered = painted_text(blocks[0])
        assert "1 alive" in rendered
        assert "1 not ready" in rendered
        assert "Deployments" in rendered and "4" in rendered

        status = painted_text(app.screen.query_one("#status"))
        assert "dal-prod-gcp" in status


@pytest.mark.asyncio
async def test_escape_returns_to_the_namespace_picker():
    app = KdApp(client=FakeClient(), namespace="api")
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert isinstance(app.screen, ReportScreen)

        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, NamespaceScreen)


class BrokenClient(FakeClient):
    def inventory(self, contexts):
        return Inventory(namespaces=(NamespaceEntry("api", (PROD, QA)),), errors={})

    def report(self, context, namespace):
        if context == QA:
            return ContextReport(context=QA, error="Unauthorized")
        return ContextReport(context=PROD, pods=summarize_pods([running_pod()]), counts={})


@pytest.mark.asyncio
async def test_a_failing_context_is_reported_as_unreachable_not_as_a_match():
    app = KdApp(client=BrokenClient(), namespace="api")
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        status = painted_text(app.screen.query_one("#status"))
        assert "1 context with api" in status
        assert "down: ams-qa-gcp" in status

        blocks = app.screen.query(".block")
        assert "Unauthorized" in painted_text(blocks[1])
        assert blocks[1].has_class("failing")
        assert not blocks[0].has_class("failing")


class MarkupClient(FakeClient):
    def inventory(self, contexts):
        return Inventory(namespaces=(NamespaceEntry("[bold]ns", (PROD,)),), errors={})

    def report(self, context, namespace):
        return ContextReport(context=PROD, pods=summarize_pods([running_pod()]), counts={})


@pytest.mark.asyncio
async def test_namespace_names_are_not_treated_as_rich_markup():
    app = KdApp(client=MarkupClient(), namespace="[bold]ns")
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert "[bold]ns" in painted_text(app.screen.query_one("#summary"))


@pytest.mark.asyncio
async def test_arrow_keys_move_the_selection_while_typing_in_the_filter():
    client = FakeClient()
    app = KdApp(client=client)
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        options = app.screen.query_one("#namespaces")
        assert options.highlighted == 0

        await pilot.press("down")
        await pilot.pause()
        assert options.highlighted == 1

        await pilot.press("up")
        await pilot.pause()
        assert options.highlighted == 0

        await pilot.press("end")
        await pilot.pause()
        assert options.highlighted == options.option_count - 1

        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert isinstance(app.screen, ReportScreen)
        assert app.screen.namespace == "billing"


@pytest.mark.asyncio
async def test_arrow_keys_do_not_disturb_the_typed_filter():
    app = KdApp(client=FakeClient())
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("a", "down", "p")
        await pilot.pause()

        assert app.screen.query_one("#filter").value == "ap"


@pytest.mark.asyncio
async def test_the_plain_theme_is_the_default_and_kubernetes_is_available():
    app = KdApp(client=FakeClient())
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.theme == "plain"
        assert app.current_theme.background == "#000000"

        app.use_theme("kubernetes")
        await pilot.pause()
        assert app.current_theme.primary == "#326CE5"


@pytest.fixture
def collapse(tmp_path):
    return UiState(tmp_path / "state.json")


@pytest.mark.asyncio
async def test_arrow_keys_walk_the_context_blocks(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        blocks = app.screen.query(ContextBlock)
        assert blocks[0].has_focus

        await pilot.press("down")
        await pilot.pause()
        assert blocks[1].has_focus

        await pilot.press("down")
        await pilot.pause()
        assert blocks[0].has_focus, "navigation wraps around"

        await pilot.press("up")
        await pilot.pause()
        assert blocks[1].has_focus


@pytest.mark.asyncio
async def test_space_folds_a_block_and_the_choice_survives_reopening(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = app.screen.query(ContextBlock)[0]
        expanded_height = block.outer_size.height

        await pilot.press("space")
        await pilot.pause()
        assert block.collapsed
        assert block.outer_size.height < expanded_height
        assert "1 alive" in painted_text(block), "a folded block still shows pod health"

        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.screen.query(ContextBlock)[0].collapsed


@pytest.mark.asyncio
async def test_folded_blocks_are_remembered_between_runs(tmp_path):
    state = tmp_path / "state.json"
    app = KdApp(client=FakeClient(), namespace="api", state=UiState(state))
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("space")
        await pilot.pause()

    reopened = KdApp(client=FakeClient(), namespace="api", state=UiState(state))
    async with reopened.run_test(size=(120, 40)) as pilot:
        await reopened.workers.wait_for_complete()
        await pilot.pause()
        blocks = reopened.screen.query(ContextBlock)
        assert blocks[0].collapsed
        assert not blocks[1].collapsed


@pytest.mark.asyncio
async def test_r_refreshes_only_the_focused_context_while_shift_r_refreshes_all(collapse):
    client = FakeClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.report_calls.clear()

        await pilot.press("down")
        await pilot.press("r")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert client.report_calls == [(QA, "api")]

        client.report_calls.clear()
        await pilot.press("R")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert sorted(client.report_calls) == [(PROD, "api"), (QA, "api")]


@pytest.mark.asyncio
async def test_the_status_line_carries_the_refresh_interval_and_the_age(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        status = painted_text(app.screen.query_one("#status"))
        assert "auto-refresh 30s" in status
        assert "updated " in status
        assert "30s" in control_text(app.screen.query_one("#interval")), (
            "the interval must be visible as a control, not only as a hidden key"
        )
        assert "auto-refresh every" in painted_text(app.screen.query_one("#interval-label"))

        await pilot.press("i")
        await pilot.pause()
        assert "auto-refresh 1m" in painted_text(app.screen.query_one("#status"))
        assert app.screen.query_one("#interval").value == 60

        await pilot.press("i")
        await pilot.pause()
        assert "auto-refresh 5m" in painted_text(app.screen.query_one("#status"))

        await pilot.press("i")
        await pilot.pause()
        assert "auto-refresh off" in painted_text(app.screen.query_one("#status"))
        assert app.screen.auto_timer is None


@pytest.mark.asyncio
async def test_a_context_with_pods_that_do_not_come_up_is_flagged_red(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = app.screen.query(ContextBlock)[0]
        assert block.has_class("failing")
        border = block.styles.border_top[1]
        assert border.r > 200 and border.g < 110 and border.b < 110, f"{border!r} is not red"


class SlowClient(FakeClient):
    """Hands out reports only when the test releases them, one gate per (context, attempt)."""

    def __init__(self):
        super().__init__()
        self.gates = {}
        self.attempts = Counter()
        self.lock = threading.Lock()

    def report(self, context, namespace):
        with self.lock:
            self.report_calls.append((context, namespace))
            self.attempts[context] += 1
            attempt = self.attempts[context]
            gate = self.gates.setdefault((context, attempt), threading.Event())
        gate.wait(timeout=5)
        return ContextReport(
            context=context,
            pods=summarize_pods([running_pod()]),
            counts={"Deployment": attempt},
        )

    def release(self, attempt):
        for (_, pending), gate in list(self.gates.items()):
            if pending == attempt:
                gate.set()

    def has_gates_for(self, attempt):
        return sum(1 for _, pending in self.gates if pending == attempt) == 2


class ExplodingClient(FakeClient):
    def report(self, context, namespace):
        raise ValueError("something unexpected")


@pytest.mark.asyncio
async def test_an_unexpected_client_failure_surfaces_instead_of_hanging_on_loading(collapse):
    app = KdApp(client=ExplodingClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = app.screen.query(ContextBlock)[0]
        assert not block.refreshing
        assert "something unexpected" in painted_text(block)
        assert block.has_class("failing")


@pytest.mark.asyncio
async def test_a_superseded_reply_cannot_overwrite_a_newer_one(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        block = screen.query(ContextBlock)[0]
        fresh = block.report
        assert fresh is not None

        stale = ContextReport(context=PROD, counts={"Deployment": 999})
        screen.deliver(stale, screen.generation[PROD] - 1)
        await pilot.pause()

        assert block.report is fresh, "a reply from a superseded request must be dropped"


@pytest.mark.asyncio
async def test_a_cluster_slower_than_the_interval_still_gets_its_data(collapse):
    """Guards the bug where a 5s auto-refresh restarted an 8s cluster into never showing."""
    client = SlowClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        while not client.has_gates_for(1):
            await pilot.pause()

        for _ in range(5):
            app.screen.reload_all()
            await pilot.pause()

        assert len(client.report_calls) == 2, "a request already in flight must not be restarted"

        client.release(1)
        await app.workers.wait_for_complete()
        await pilot.pause()

        blocks = app.screen.query(ContextBlock)
        assert all(block.report is not None for block in blocks)
        assert not any(block.refreshing for block in blocks)


@pytest.mark.asyncio
async def test_leaving_the_report_screen_stops_its_timers_and_workers(collapse):
    client = SlowClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        while not client.has_gates_for(1):
            await pilot.pause()
        screen = app.screen

        await pilot.press("escape")
        await pilot.pause()
        assert screen.auto_timer is None and screen.clock_timer is None

        client.release(1)
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert isinstance(app.screen, NamespaceScreen)


@pytest.mark.asyncio
async def test_folded_contexts_are_skipped_by_refresh_all(collapse):
    client = FakeClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("space")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.report_calls.clear()

        await pilot.press("R")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert client.report_calls == [(QA, "api")], "the folded context must be left alone"


@pytest.mark.asyncio
async def test_auto_refresh_skips_folded_contexts(collapse):
    client = FakeClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("space")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.report_calls.clear()

        app.screen.reload_all()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert [context for context, _ in client.report_calls] == [QA]


@pytest.mark.asyncio
async def test_r_still_refreshes_a_folded_context_on_demand(collapse):
    client = FakeClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("space")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.report_calls.clear()

        await pilot.press("r")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert client.report_calls == [(PROD, "api")]


@pytest.mark.asyncio
async def test_unfolding_a_context_refreshes_it_at_once(collapse):
    client = FakeClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("space")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.report_calls.clear()

        await pilot.press("space")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert client.report_calls == [(PROD, "api")]
        assert not app.screen.query(ContextBlock)[0].collapsed


@pytest.mark.asyncio
async def test_the_interval_control_drives_the_timer_and_is_remembered(tmp_path):
    path = tmp_path / "state.json"
    app = KdApp(client=FakeClient(), namespace="api", state=UiState(path))
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        select = app.screen.query_one("#interval")
        assert select.value == 30

        select.value = 5
        await pilot.pause()
        assert app.screen.interval == 5
        assert app.screen.auto_timer is not None
        assert "5s" in control_text(select)

    reopened = KdApp(client=FakeClient(), namespace="api", state=UiState(path))
    async with reopened.run_test(size=(140, 40)) as pilot:
        await reopened.workers.wait_for_complete()
        await pilot.pause()
        assert reopened.screen.query_one("#interval").value == 5
        assert reopened.screen.interval == 5


@pytest.mark.asyncio
async def test_eleven_themes_are_available_including_cyberpunk(collapse):
    app = KdApp(client=FakeClient(), state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert len(THEME_NAMES) == 12
        assert "cyberpunk" in THEME_NAMES
        assert app.theme == "plain"

        picker = app.screen.query_one("#theme")
        assert [value for _, value in picker._options] == list(THEME_NAMES)


@pytest.mark.asyncio
async def test_switching_theme_repaints_the_report_and_is_remembered(tmp_path):
    path = tmp_path / "state.json"
    app = KdApp(client=FakeClient(), namespace="api", state=UiState(path))
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = app.screen.query(ContextBlock)[0]
        assert block.palette is palette_of("plain")

        app.screen.query_one("#theme").value = "cyberpunk"
        await pilot.pause()

        assert app.theme == "cyberpunk"
        assert block.palette is palette_of("cyberpunk")
        border = block.styles.border_top[1]
        assert border.r > 200 and border.g < 80, "the cyberpunk error colour must be in use"

    reopened = KdApp(client=FakeClient(), namespace="api", state=UiState(path))
    async with reopened.run_test(size=(140, 40)) as pilot:
        await reopened.workers.wait_for_complete()
        await pilot.pause()
        assert reopened.theme == "cyberpunk"
        assert reopened.screen.query_one("#theme").value == "cyberpunk"


@pytest.mark.asyncio
async def test_the_theme_key_cycles_through_every_theme(collapse):
    app = KdApp(client=FakeClient(), state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        seen = [app.theme]
        for _ in range(len(THEME_NAMES) - 1):
            await pilot.press("ctrl+t")
            await pilot.pause()
            seen.append(app.theme)

        assert sorted(seen) == sorted(THEME_NAMES)


@pytest.mark.asyncio
async def test_the_theme_key_works_while_the_namespace_filter_has_focus(collapse):
    app = KdApp(client=FakeClient(), state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("a")
        await pilot.press("ctrl+t")
        await pilot.pause()

        assert app.theme != "plain"
        assert app.screen.query_one("#filter").value == "a", "typing must survive the shortcut"


@pytest.mark.asyncio
async def test_the_header_shows_a_health_tally(collapse):
    app = KdApp(client=BrokenClient(), namespace="api", state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        tally = painted_text(app.screen.query_one("#health"))
        assert "1 healthy" in tally
        assert "1 down" in tally


@pytest.mark.asyncio
async def test_the_health_tally_counts_contexts_that_are_still_loading(collapse):
    client = SlowClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        while not client.has_gates_for(1):
            await pilot.pause()

        assert "2 loading" in painted_text(app.screen.query_one("#health"))

        client.release(1)
        await app.workers.wait_for_complete()
        await pilot.pause()

        tally = painted_text(app.screen.query_one("#health"))
        assert "2 healthy" in tally
        assert "loading" not in tally


class RollingClient(FakeClient):
    """A namespace caught mid-rollout: two image versions live at once."""

    def report(self, context, namespace):
        pods = [
            running_pod(image="acme/app:1.42.0"),
            running_pod(image="acme/app:1.42.0"),
            running_pod(image="acme/app:1.41.3", ready=False),
        ]
        return ContextReport(
            context=context,
            pods=summarize_pods(pods),
            counts={},
            images=group_by_image(pods),
        )


@pytest.mark.asyncio
async def test_a_single_image_version_is_shown_once(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = painted_text(app.screen.query(ContextBlock)[0])
        assert "image" in block
        assert "app:1.42.0" in block
        assert "versions live" not in block


@pytest.mark.asyncio
async def test_pods_on_different_images_are_listed_separately(collapse):
    app = KdApp(client=RollingClient(), namespace="api", state=collapse)
    async with app.run_test(size=(140, 44)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = painted_text(app.screen.query(ContextBlock)[0])
        assert "2 versions live" in block

        newer = next(line for line in block.splitlines() if "app:1.42.0" in line)
        older = next(line for line in block.splitlines() if "app:1.41.3" in line)
        assert "2 pods" in newer and "2 alive" in newer
        assert "1 pod  " in older and "1 not ready" in older


@pytest.mark.asyncio
async def test_a_folded_block_still_reveals_a_split_rollout(collapse):
    app = KdApp(client=RollingClient(), namespace="api", state=collapse)
    async with app.run_test(size=(140, 44)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("space")
        await pilot.pause()

        folded = painted_text(app.screen.query(ContextBlock)[0])
        assert "2 versions live" in folded


def pod_json(name, image="acme/app:1.42.0", ready=True, restarts=0, waiting=None, node="node-a"):
    state = {"waiting": {"reason": waiting}} if waiting else {"running": {}}
    return {
        "kind": "Pod",
        "metadata": {"name": name, "creationTimestamp": "2026-08-17T00:00:00+00:00"},
        "spec": {"containers": [{"name": "app", "image": image}], "nodeName": node},
        "status": {
            "phase": "Running",
            "startTime": "2026-08-17T00:00:00+00:00",
            "containerStatuses": [
                {
                    "name": "app",
                    "ready": ready,
                    "restartCount": restarts,
                    "image": image,
                    "state": state,
                    "lastState": (
                        {"terminated": {"reason": "OOMKilled", "exitCode": 137}} if restarts else {}
                    ),
                }
            ],
        },
    }


class PodClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.pods_calls = []

    def pods(self, context, namespace):
        from kd.kube import pod_details

        self.pods_calls.append((context, namespace))
        return pod_details(
            [
                pod_json("api-7d9f-abcde"),
                pod_json("api-7d9f-fghij", ready=False, restarts=3, waiting="CrashLoopBackOff"),
            ],
            usage={"api-7d9f-abcde": ("12m", "64Mi")},
        )


@pytest.mark.asyncio
async def test_enter_opens_the_pod_list_while_space_only_folds(collapse):
    client = PodClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("space")
        await pilot.pause()
        assert isinstance(app.screen, ReportScreen), "space must not leave the report"
        assert app.screen.query(ContextBlock)[0].collapsed

        await pilot.press("space")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert isinstance(app.screen, PodScreen)
        assert client.pods_calls == [(PROD, "api")]


@pytest.mark.asyncio
async def test_the_pod_list_shows_usage_restarts_age_and_image(collapse):
    app = KdApp(client=PodClient(), namespace="api", state=collapse)
    async with app.run_test(size=(170, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        table = painted_text(app.screen.query_one("#pods"))
        assert "api-7d9f-abcde" in table
        assert "12m" in table and "64Mi" in table
        assert "CrashLoopBackOff" in table
        assert "OOMKilled" in table
        assert "app:1.42.0" in table
        assert "node-a" in table

        status = painted_text(app.screen.query_one("#status"))
        assert "2 pods" in status
        assert "1 unhealthy" in status
        assert "3 restarts" in status


@pytest.mark.asyncio
async def test_the_pod_list_says_when_no_metrics_are_available(collapse):
    class NoMetricsClient(PodClient):
        def pods(self, context, namespace):
            from kd.kube import pod_details

            return pod_details([pod_json("api-1")], usage={})

    app = KdApp(client=NoMetricsClient(), namespace="api", state=collapse)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert "no metrics-server" in painted_text(app.screen.query_one("#status"))


@pytest.mark.asyncio
async def test_a_failing_pod_query_is_reported_on_the_screen(collapse):
    class AngryClient(PodClient):
        def pods(self, context, namespace):
            raise RuntimeError("pods is forbidden")

    app = KdApp(client=AngryClient(), namespace="api", state=collapse)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert "pods is forbidden" in painted_text(app.screen.query_one("#status"))


@pytest.mark.asyncio
async def test_partial_metrics_are_called_out(collapse):
    class PartialClient(PodClient):
        def pods(self, context, namespace):
            from kd.kube import pod_details

            return pod_details(
                [pod_json("api-1"), pod_json("api-2")],
                usage={"api-1": ("12m", "64Mi")},
            )

    app = KdApp(client=PartialClient(), namespace="api", state=collapse)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert "metrics for 1 of 2 pods" in painted_text(app.screen.query_one("#status"))


@pytest.mark.asyncio
async def test_a_superseded_pod_reload_cannot_overwrite_a_newer_one(collapse):
    class GatedPodClient(PodClient):
        def __init__(self):
            super().__init__()
            self.gates = {}
            self.attempts = 0
            self.lock = threading.Lock()

        def pods(self, context, namespace):
            from kd.kube import pod_details

            with self.lock:
                self.attempts += 1
                attempt = self.attempts
                gate = self.gates.setdefault(attempt, threading.Event())
            gate.wait(timeout=5)
            return pod_details([pod_json(f"api-attempt-{attempt}")], usage={})

    client = GatedPodClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        while 1 not in client.gates:
            await pilot.pause()

        await pilot.press("r")
        await pilot.pause()
        while 2 not in client.gates:
            await pilot.pause()

        client.gates[2].set()
        await pilot.pause()
        await pilot.pause()
        client.gates[1].set()
        await app.workers.wait_for_complete()
        await pilot.pause()

        table = painted_text(app.screen.query_one("#pods"))
        assert "api-attempt-2" in table
        assert "api-attempt-1" not in table


@pytest.mark.asyncio
async def test_the_selected_context_block_is_filled_and_arrows_move_the_selection(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(100, 20)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        blocks = app.screen.query(ContextBlock)
        assert blocks[0].has_focus

        selected = blocks[0].styles.background
        resting = blocks[1].styles.background
        assert selected != resting, "the selected block must be filled, not just outlined"

        await pilot.press("down")
        await pilot.pause()
        assert blocks[1].has_focus, "arrows must move the selection, not scroll the list"
        assert blocks[1].styles.background == selected
        assert blocks[0].styles.background == resting

        await pilot.press("up")
        await pilot.pause()
        assert blocks[0].has_focus


@pytest.mark.asyncio
async def test_shift_arrows_reorder_the_context_blocks(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert [block.context for block in app.screen.query(ContextBlock)] == [PROD, QA]

        await pilot.press("shift+down")
        await pilot.pause()

        moved = app.screen.query(ContextBlock)
        assert [block.context for block in moved] == [QA, PROD]
        assert moved[1].has_focus, "the moved block keeps the selection"
        assert collapse.context_order.index(QA) < collapse.context_order.index(PROD)

        await pilot.press("shift+up")
        await pilot.pause()
        assert [block.context for block in app.screen.query(ContextBlock)] == [PROD, QA]


@pytest.mark.asyncio
async def test_reordering_at_the_edge_does_nothing(collapse):
    app = KdApp(client=FakeClient(), namespace="api", state=collapse)
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("shift+up")
        await pilot.pause()
        assert [block.context for block in app.screen.query(ContextBlock)] == [PROD, QA]


@pytest.mark.asyncio
async def test_the_order_carries_to_another_namespace_but_folding_does_not(tmp_path):
    class TwoNamespaceClient(FakeClient):
        def inventory(self, contexts):
            return Inventory(
                namespaces=(
                    NamespaceEntry("api", (PROD, QA)),
                    NamespaceEntry("billing", (PROD, QA)),
                ),
                errors={},
            )

    state = UiState(tmp_path / "state.json")
    app = KdApp(client=TwoNamespaceClient(), namespace="api", state=state)
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("shift+down")
        await pilot.pause()
        await pilot.press("space")
        await pilot.pause()
        assert [block.context for block in app.screen.query(ContextBlock)] == [QA, PROD]
        assert app.screen.query(ContextBlock)[1].collapsed

        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("b", "i")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.screen.namespace == "billing"
        blocks = app.screen.query(ContextBlock)
        assert [block.context for block in blocks] == [QA, PROD], "order is global"
        assert not any(block.collapsed for block in blocks), "folding stays with its namespace"


@pytest.mark.asyncio
async def test_left_goes_back_and_right_goes_into_the_pods(collapse):
    app = KdApp(client=PodClient(), namespace="api", state=collapse)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert isinstance(app.screen, ReportScreen)

        await pilot.press("right")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert isinstance(app.screen, PodScreen)

        await pilot.press("left")
        await pilot.pause()
        assert isinstance(app.screen, ReportScreen)

        await pilot.press("left")
        await pilot.pause()
        assert isinstance(app.screen, NamespaceScreen)


@pytest.mark.asyncio
async def test_arrows_still_edit_the_filter_on_the_namespace_screen(collapse):
    app = KdApp(client=FakeClient(), state=collapse)
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("a", "p", "left", "left", "x")
        await pilot.pause()

        assert app.screen.query_one("#filter").value == "xap", "left must move the text cursor here"
        assert isinstance(app.screen, NamespaceScreen)


@pytest.mark.asyncio
async def test_a_refresh_in_flight_does_not_hide_the_age_of_the_data(collapse):
    client = SlowClient()
    app = KdApp(client=client, namespace="api", state=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        while not client.has_gates_for(1):
            await pilot.pause()

        block = app.screen.query(ContextBlock)[0]
        assert "loading…" in block.border_subtitle

        client.release(1)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert "just now" in block.border_subtitle

        block.mark_refreshing()
        await pilot.pause()
        assert "just now" in block.border_subtitle, "an in-flight refresh must not erase the age"
        assert "↻" in block.border_subtitle
