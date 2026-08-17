import threading
from collections import Counter

import pytest
from textual.geometry import Region

from kd.app import ContextBlock, KdApp, NamespaceScreen, ReportScreen
from kd.kube import ContextReport, Inventory, NamespaceEntry, summarize_pods
from kd.state import CollapseState

PROD = "gke_acme_europe-west4_ams-prod-gcp"
QA = "gke_acme_europe-west4_ams-qa-gcp"
OTHER = "gke_acme_us-central1_dal-prod-gcp"


def running_pod(ready=True):
    return {
        "kind": "Pod",
        "metadata": {"name": "p"},
        "status": {
            "phase": "Running",
            "containerStatuses": [{"ready": ready, "restartCount": 0, "state": {"running": {}}}],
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
        return ContextReport(
            context=context,
            pods=summarize_pods([running_pod(), running_pod(ready=False)]),
            counts={"Deployment": 4, "ConfigMap": 7, "ReplicaSet": 11},
        )


def painted_text(widget):
    """What the widget actually paints, so a zero-sized block cannot pass as rendered."""
    size = widget.outer_size
    assert size.width > 0 and size.height > 0, f"{widget} painted nothing"
    region = Region(0, 0, size.width, size.height)
    return "\n".join(strip.text for strip in widget.render_lines(region))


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
        assert [block.border_title for block in blocks] == ["ams-prod-gcp", "ams-qa-gcp"]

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
async def test_the_kubernetes_theme_is_active():
    app = KdApp(client=FakeClient())
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.theme == "kubernetes"
        assert app.current_theme.primary == "#326CE5"


@pytest.fixture
def collapse(tmp_path):
    return CollapseState(tmp_path / "state.json")


@pytest.mark.asyncio
async def test_arrow_keys_walk_the_context_blocks(collapse):
    app = KdApp(client=FakeClient(), namespace="api", collapse=collapse)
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
    app = KdApp(client=FakeClient(), namespace="api", collapse=collapse)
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
    app = KdApp(client=FakeClient(), namespace="api", collapse=CollapseState(state))
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("space")
        await pilot.pause()

    reopened = KdApp(client=FakeClient(), namespace="api", collapse=CollapseState(state))
    async with reopened.run_test(size=(120, 40)) as pilot:
        await reopened.workers.wait_for_complete()
        await pilot.pause()
        blocks = reopened.screen.query(ContextBlock)
        assert blocks[0].collapsed
        assert not blocks[1].collapsed


@pytest.mark.asyncio
async def test_r_refreshes_only_the_focused_context_while_shift_r_refreshes_all(collapse):
    client = FakeClient()
    app = KdApp(client=client, namespace="api", collapse=collapse)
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
    app = KdApp(client=FakeClient(), namespace="api", collapse=collapse)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        status = painted_text(app.screen.query_one("#status"))
        assert "auto-refresh every 30s" in status
        assert "updated " in status

        await pilot.press("i")
        await pilot.pause()
        assert "auto-refresh every 60s" in painted_text(app.screen.query_one("#status"))

        await pilot.press("i")
        await pilot.pause()
        assert "auto-refresh every 300s" in painted_text(app.screen.query_one("#status"))

        await pilot.press("i")
        await pilot.pause()
        assert "auto-refresh off" in painted_text(app.screen.query_one("#status"))


@pytest.mark.asyncio
async def test_a_context_with_pods_that_do_not_come_up_is_flagged_red(collapse):
    app = KdApp(client=FakeClient(), namespace="api", collapse=collapse)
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
    app = KdApp(client=ExplodingClient(), namespace="api", collapse=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        block = app.screen.query(ContextBlock)[0]
        assert not block.refreshing
        assert "something unexpected" in painted_text(block)
        assert block.has_class("failing")


@pytest.mark.asyncio
async def test_a_superseded_refresh_cannot_overwrite_a_newer_one(collapse):
    client = SlowClient()
    app = KdApp(client=client, namespace="api", collapse=collapse)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        while not client.has_gates_for(1):
            await pilot.pause()

        await pilot.press("R")
        await pilot.pause()
        while not client.has_gates_for(2):
            await pilot.pause()

        client.release(2)
        await pilot.pause()
        await pilot.pause()
        client.release(1)
        await app.workers.wait_for_complete()
        await pilot.pause()

        for block in app.screen.query(ContextBlock):
            assert block.report is not None
            assert block.report.counts["Deployment"] == 2, (
                "the stale first-round reply must not replace the newer one"
            )


@pytest.mark.asyncio
async def test_leaving_the_report_screen_stops_its_timers_and_workers(collapse):
    client = SlowClient()
    app = KdApp(client=client, namespace="api", collapse=collapse)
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
