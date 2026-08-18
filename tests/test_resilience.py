import contextlib

import pytest

from kd.app import MAX_CONTEXT_FAILURES, ContextBlock, KdApp
from kd.kube import AuthExpired, ContextReport, Inventory, KubectlError, NamespaceEntry, PodDetail

from .conftest import PROD, QA


class FlakyClient:
    """Fails for one context forever, answers for the other."""

    def __init__(self, failing=QA, error="Unable to connect to the server"):
        self.failing = failing
        self.error = error
        self.calls = []

    def contexts(self):
        return [PROD, QA]

    def inventory(self, contexts):
        return Inventory(namespaces=(NamespaceEntry("api", (PROD, QA)),), errors={})

    def report(self, context, namespace):
        self.calls.append(context)
        if context == self.failing:
            return ContextReport(context=context, error=self.error)
        return ContextReport(context=context)

    def pods(self, context, namespace):
        return ()


async def settle(app, pilot):
    """Wait for the workers, tolerating the cancellation that a fail-fast exit causes."""
    with contextlib.suppress(Exception):  # a cancelled worker is what we may be waiting for
        await app.workers.wait_for_complete()
    await pilot.pause()


def block_of(app, context):
    return next(block for block in app.screen.query(ContextBlock) if block.context == context)


@pytest.mark.asyncio
async def test_a_context_that_keeps_failing_stops_being_polled(state):
    client = FlakyClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        for _ in range(MAX_CONTEXT_FAILURES + 4):
            app.screen.reload_all()
            await app.workers.wait_for_complete()
            await pilot.pause()

        assert client.calls.count(QA) == MAX_CONTEXT_FAILURES, "kd must give up, not keep retrying"
        assert client.calls.count(PROD) > MAX_CONTEXT_FAILURES, "the healthy context keeps going"
        assert "gave up" in block_of(app, QA).border_subtitle


@pytest.mark.asyncio
async def test_an_explicit_retry_revives_a_context_kd_gave_up_on(state):
    client = FlakyClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)
        for _ in range(MAX_CONTEXT_FAILURES + 1):
            app.screen.reload_all()
            await app.workers.wait_for_complete()
            await pilot.pause()

        attempts = client.calls.count(QA)
        block_of(app, QA).focus()
        await pilot.press("r")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert client.calls.count(QA) == attempts + 1


@pytest.mark.asyncio
async def test_a_recovered_context_is_polled_again(state):
    client = FlakyClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        app.screen.reload_all()
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.failing = None

        app.screen.reload_all()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.screen.failures.get(QA) is None
        assert QA not in app.screen.paused


@pytest.mark.asyncio
async def test_kd_quits_when_every_context_keeps_failing(state):
    client = FlakyClient(failing=None)
    client.report = lambda context, namespace: ContextReport(context=context, error="i/o timeout")
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)
        for _ in range(MAX_CONTEXT_FAILURES + 1):
            if app.stopping:
                break
            app.screen.reload_all()
            await settle(app, pilot)

        assert app.stopping
        assert app.return_code == 1


@pytest.mark.asyncio
async def test_expired_credentials_quit_with_the_gcloud_advice(state):
    class LoggedOutClient(FlakyClient):
        def report(self, context, namespace):
            raise AuthExpired("cloud credentials expired — run `gcloud auth login`")

    app = KdApp(client=LoggedOutClient(), namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)

        assert app.stopping
        assert app.return_code == 1


@pytest.mark.asyncio
async def test_expired_credentials_during_the_scan_quit_too(state):
    class LoggedOutClient(FlakyClient):
        def inventory(self, contexts):
            raise AuthExpired("cloud credentials expired — run `gcloud auth login`")

    app = KdApp(client=LoggedOutClient(), state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)

        assert app.stopping


@pytest.mark.asyncio
async def test_nothing_is_requested_once_kd_is_shutting_down(state):
    client = FlakyClient(failing=None)
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        app.stop_for_error("stopping on purpose")
        client.calls.clear()
        app.screen.reload_all()
        await pilot.pause()

        assert client.calls == []


def test_the_auth_failure_of_a_real_gke_login_is_recognised():
    from kd.kube import auth_expired

    assert auth_expired(LOGGED_OUT_STDERR)
    assert not auth_expired('Error from server (NotFound): namespaces "nope" not found')
    assert not auth_expired("error: You must be logged in to the server (Unauthorized)")


class FakePopen:
    """Stands in for a kubectl process, communicate() and all."""

    def __init__(self, stdout="", stderr="", returncode=0):
        self._out = stdout
        self._err = stderr
        self.returncode = returncode
        self.pid = 424242

    def communicate(self, timeout=None):
        return self._out, self._err


LOGGED_OUT_STDERR = (
    "print credential failed with error: failure while executing gcloud, with args "
    "[config config-helper --format=json]: exit status 1 (err: ERROR: "
    "(gcloud.config.config-helper) You do not currently have an active account selected.\n"
    "Please run:\n\n  $ gcloud auth login\n)\n"
    "Unable to connect to the server: getting credentials: exec: executable "
    "gke-gcloud-auth-plugin failed with exit code 1"
)


def test_a_kubectl_auth_failure_raises_auth_expired(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    monkeypatch.setattr(
        "subprocess.Popen",
        lambda *a, **k: FakePopen(stderr=LOGGED_OUT_STDERR, returncode=1),
    )
    with pytest.raises(AuthExpired):
        client.contexts()


def test_a_report_of_a_logged_out_cluster_is_hopeless(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    monkeypatch.setattr(
        "subprocess.Popen",
        lambda *a, **k: FakePopen(stderr=LOGGED_OUT_STDERR, returncode=1),
    )
    with pytest.raises(AuthExpired):
        client.report("ctx", "api")


def test_a_broken_auth_plugin_is_not_mistaken_for_an_expired_login():
    from kd.kube import auth_expired

    assert not auth_expired(
        "Unable to connect to the server: getting credentials: exec: executable "
        "gke-gcloud-auth-plugin not found"
    )
    assert not auth_expired(
        "getting credentials: exec: executable gke-gcloud-auth-plugin failed with exit code 1"
    )
    assert auth_expired(LOGGED_OUT_STDERR)


def test_metrics_are_only_asked_for_once_per_context(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    calls = []

    class Result:
        def __init__(self, stdout="", stderr="", returncode=0):
            self.stdout = stdout
            self.stderr = stderr
            self.returncode = returncode

    def fake_run(args, context=None):
        calls.append(args[0])
        if args[0] == "top":
            return Result(stderr="error: Metrics API not available", returncode=1)
        return Result(stdout='{"items": []}')

    monkeypatch.setattr(client, "_run", fake_run)
    client.pods("ctx", "api")
    client.pods("ctx", "api")
    client.pods("ctx", "api")

    assert calls.count("top") == 1, "a cluster without metrics will not grow them by asking again"


def test_pods_still_come_back_without_metrics(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    body = (
        '{"items": [{"kind": "Pod", "metadata": {"name": "api-1"}, '
        '"spec": {"containers": [{"name": "app", "image": "acme/app:1.0"}]}, '
        '"status": {"phase": "Running", "containerStatuses": '
        '[{"name": "app", "ready": true, "restartCount": 0, "image": "acme/app:1.0"}]}}]}'
    )

    def fake_run(args, context=None):
        if args[0] == "top":
            raise KubectlError("timed out after 30s")

        class Result:
            stdout = body
            stderr = ""
            returncode = 0

        return Result()

    monkeypatch.setattr(client, "_run", fake_run)
    pods = client.pods("ctx", "api")

    assert len(pods) == 1
    assert isinstance(pods[0], PodDetail)
    assert pods[0].cpu is None


class OneLoggedOutContext(FlakyClient):
    """Only one cluster refuses credentials; the rest are fine."""

    def report(self, context, namespace):
        self.calls.append(context)
        if context == QA:
            raise AuthExpired("cloud credentials expired — run `gcloud auth login`")
        return ContextReport(context=context)


@pytest.mark.asyncio
async def test_one_logged_out_context_does_not_take_the_app_down(state):
    client = OneLoggedOutContext()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)

        assert not app.stopping, "a single cluster refusing credentials is not a reason to quit"
        assert QA in app.screen.paused, "but kd stops asking it immediately"
        assert "gcloud auth login" in block_of(app, QA).border_title + str(
            block_of(app, QA).report.error
        )

        calls_before = client.calls.count(QA)
        app.screen.reload_all()
        await settle(app, pilot)
        assert client.calls.count(QA) == calls_before, "no retry loop against an expired login"


@pytest.mark.asyncio
async def test_every_context_logged_out_quits_at_the_scan(state):
    class AllLoggedOut(FlakyClient):
        def inventory(self, contexts):
            from kd.kube import KubectlClient

            client = KubectlClient()
            client._run = lambda args, context=None: (_ for _ in ()).throw(
                AuthExpired("cloud credentials expired — run `gcloud auth login`")
            )
            return client.inventory(contexts)

    app = KdApp(client=AllLoggedOut(), state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)

        assert app.stopping, "no credentials anywhere means kd cannot do anything"


def test_inventory_only_gives_up_when_every_context_is_logged_out(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()

    def namespaces(context):
        if context == "logged-out":
            raise AuthExpired("cloud credentials expired")
        return ["api"]

    monkeypatch.setattr(client, "namespaces", namespaces)
    inventory = client.inventory(["good", "logged-out"])
    assert inventory.contexts_with("api") == ("good",)

    with pytest.raises(AuthExpired):
        client.inventory(["logged-out"])


def test_the_age_label_is_coarse_so_the_screen_does_not_repaint_every_second():
    from kd.render import ago

    assert ago(None) == "never"
    assert ago(0) == "just now"
    assert ago(9) == "just now"
    assert ago(10) == "10s ago"
    assert ago(19) == "10s ago"
    assert ago(59) == "50s ago"
    assert ago(60) == "1m ago"
    assert ago(3600) == "1h ago"

    a_minute = {ago(second) for second in range(60)}
    assert len(a_minute) == 6, "at most six distinct labels in the first minute, not sixty"


@pytest.mark.asyncio
async def test_the_clock_coarsens_once_nothing_on_screen_changes(state):
    from kd.app import COARSE_CLOCK, FINE_CLOCK

    client = FlakyClient(failing=None)
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)
        screen = app.screen

        assert screen.clock_period == FINE_CLOCK, "fresh data still ticks finely"

        for block in screen.blocks:
            block.report.updated_at -= 120
        screen.retime()
        await pilot.pause()
        assert screen.clock_period == COARSE_CLOCK
        assert screen.clock_timer is not None

        screen.inflight.add(PROD)
        screen.retime()
        await pilot.pause()
        assert screen.clock_period == FINE_CLOCK, "a request in flight wakes the clock up again"
        screen.inflight.discard(PROD)


@pytest.mark.asyncio
async def test_the_exit_message_carries_the_actionable_advice(state):
    class AllLoggedOut(FlakyClient):
        def report(self, context, namespace):
            raise AuthExpired("cloud credentials expired — run `gcloud auth login`")

    app = KdApp(client=AllLoggedOut(), namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)

        assert app.stopping
        assert "gcloud auth login" in (app.stop_message or "")


@pytest.mark.asyncio
async def test_kd_stays_up_while_any_scanned_context_is_still_usable(state):
    """The namespace lives in two failing clusters, but a third cluster is fine — keep running."""

    class NarrowNamespace(FlakyClient):
        def contexts(self):
            return [PROD, QA, "gke_acme_us-central1_dal-prod-gcp"]

        def inventory(self, contexts):
            return Inventory(namespaces=(NamespaceEntry("api", (PROD, QA)),), errors={})

        def report(self, context, namespace):
            self.calls.append(context)
            return ContextReport(context=context, error="i/o timeout")

    app = KdApp(client=NarrowNamespace(), namespace="api", state=state)
    async with app.run_test(size=(140, 40)) as pilot:
        await settle(app, pilot)
        for _ in range(MAX_CONTEXT_FAILURES + 1):
            app.screen.reload_all()
            await settle(app, pilot)

        assert app.screen.paused == {PROD, QA}
        assert not app.stopping, "a healthy context elsewhere means kd still has work to do"


def test_metrics_stay_available_after_an_empty_namespace(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    tops = []

    class Result:
        def __init__(self, stdout="", returncode=0):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = returncode

    def fake_run(args, context=None):
        if args[0] == "top":
            tops.append(context)
            return Result(stdout="" if len(tops) == 1 else "api-1   12m   64Mi\n")
        return Result(stdout='{"items": []}')

    monkeypatch.setattr(client, "_run", fake_run)
    client.pods("ctx", "empty-namespace")
    client.pods("ctx", "busy-namespace")

    assert len(tops) == 2, "an empty namespace says nothing about the metrics API"


def test_a_context_without_metrics_does_not_mute_the_others(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    tops = []

    class Result:
        def __init__(self, stdout="", returncode=0):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = returncode

    def fake_run(args, context=None):
        if args[0] == "top":
            tops.append(context)
            return Result(returncode=1) if context == "no-metrics" else Result("api-1  12m  64Mi\n")
        return Result(stdout='{"items": []}')

    monkeypatch.setattr(client, "_run", fake_run)
    client.pods("no-metrics", "api")
    client.pods("no-metrics", "api")
    client.pods("with-metrics", "api")
    client.pods("with-metrics", "api")

    assert tops.count("no-metrics") == 1
    assert tops.count("with-metrics") == 2
