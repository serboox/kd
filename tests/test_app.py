import pytest
from textual.geometry import Region

from kd.app import KdApp, NamespaceScreen, ReportScreen
from kd.kube import ContextReport, Inventory, NamespaceEntry, summarize_pods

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
        self.reports_calls = []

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

    def reports(self, contexts, namespace):
        self.reports_calls.append((tuple(contexts), namespace))
        return [
            ContextReport(
                context=context,
                pods=summarize_pods([running_pod(), running_pod(ready=False)]),
                counts={"Deployment": 4, "ConfigMap": 7, "ReplicaSet": 11},
            )
            for context in contexts
        ]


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
        assert client.reports_calls == [((PROD, QA), "api")]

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

    def reports(self, contexts, namespace):
        return [
            ContextReport(context=PROD, pods=summarize_pods([running_pod()]), counts={}),
            ContextReport(context=QA, error="Unauthorized"),
        ]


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
        assert "unreachable: ams-qa-gcp" in status

        blocks = app.screen.query(".block")
        assert "Unauthorized" in painted_text(blocks[1])


class MarkupClient(FakeClient):
    def inventory(self, contexts):
        return Inventory(namespaces=(NamespaceEntry("[bold]ns", (PROD,)),), errors={})

    def reports(self, contexts, namespace):
        return [ContextReport(context=PROD, pods=summarize_pods([running_pod()]), counts={})]


@pytest.mark.asyncio
async def test_namespace_names_are_not_treated_as_rich_markup():
    app = KdApp(client=MarkupClient(), namespace="[bold]ns")
    async with app.run_test(size=(120, 30)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert "[bold]ns" in painted_text(app.screen.query_one("#summary"))
