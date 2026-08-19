import threading

import pytest
from textual.geometry import Region

from kd.app import KdApp, LogScreen, PodScreen
from kd.kube import ContextReport, Inventory, NamespaceEntry, pod_details

from .conftest import PROD, QA


def pod_json(name, containers=("app",)):
    return {
        "kind": "Pod",
        "metadata": {"name": name, "creationTimestamp": "2026-08-19T00:00:00+00:00"},
        "spec": {"containers": [{"name": c, "image": f"acme/{c}:1.0"} for c in containers]},
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {"name": c, "ready": True, "restartCount": 0, "image": f"acme/{c}:1.0"}
                for c in containers
            ],
        },
    }


class LoggingClient:
    def __init__(self, containers=("app",)):
        self.containers = containers
        self.log_calls = []
        self.follow_calls = []
        self.follow_started = threading.Event()
        self.follow_closed = threading.Event()
        self.release = threading.Event()

    def contexts(self):
        return [PROD, QA]

    def inventory(self, contexts):
        return Inventory(namespaces=(NamespaceEntry("api", (PROD,)),), errors={})

    def report(self, context, namespace):
        return ContextReport(context=context)

    def pods(self, context, namespace):
        return pod_details([pod_json("api-1", self.containers), pod_json("api-2")])

    def logs(self, context, namespace, pod, container=None, previous=False, tail=500):
        self.log_calls.append((pod, container, previous))
        which = "previous run" if previous else "current run"
        return f"first line of {pod} [{container}] {which}\nsecond line\n"

    def follow_logs(self, context, namespace, pod, container=None, tail=500):
        self.follow_calls.append((pod, container))
        return FakeStream(self)


class FakeStream:
    """Mimics kd.kube.LogStream: lines until stopped, and a stop that actually stops it."""

    def __init__(self, client):
        self.client = client
        self.stopped = threading.Event()

    def lines(self):
        self.client.follow_started.set()
        yield "streamed line one\n"
        yield "streamed line two\n"
        self.stopped.wait(timeout=5)
        self.client.follow_closed.set()

    def stop(self):
        self.stopped.set()
        self.client.follow_closed.set()


def painted(widget):
    size = widget.outer_size
    region = Region(0, 0, size.width, size.height)
    return "\n".join(strip.text for strip in widget.render_lines(region))


async def open_logs(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()
    await pilot.press("right")
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()
    await pilot.press("right")
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()


@pytest.mark.asyncio
async def test_enter_on_a_pod_opens_its_log(state):
    client = LoggingClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)

        assert isinstance(app.screen, LogScreen)
        assert app.screen.pod.name == "api-1"
        assert client.log_calls == [("api-1", "app", False)]

        log = painted(app.screen.query_one("#log"))
        assert "first line of api-1" in log
        assert "second line" in log


@pytest.mark.asyncio
async def test_left_returns_from_the_log_to_the_pods(state):
    app = KdApp(client=LoggingClient(), namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)
        await pilot.press("left")
        await pilot.pause()

        assert isinstance(app.screen, PodScreen)


@pytest.mark.asyncio
async def test_p_switches_to_the_previous_run(state):
    client = LoggingClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)
        client.log_calls.clear()

        await pilot.press("p")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert client.log_calls == [("api-1", "app", True)]
        assert "previous run" in painted(app.screen.query_one("#log"))


@pytest.mark.asyncio
async def test_c_cycles_containers_only_when_there_are_several(state):
    client = LoggingClient(containers=("app", "proxy"))
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)
        assert app.screen.container == "app"

        await pilot.press("c")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.screen.container == "proxy"
        assert client.log_calls[-1] == ("api-1", "proxy", False)


@pytest.mark.asyncio
async def test_f_follows_the_log_and_leaving_stops_the_stream(state):
    client = LoggingClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)

        await pilot.press("f")
        await pilot.pause()
        assert client.follow_started.wait(timeout=5)
        for _ in range(10):
            await pilot.pause()

        screen = app.screen
        assert screen.following
        assert "streamed line one" in painted(screen.query_one("#log"))
        assert "following" in painted(screen.query_one("#logmode"))

        await pilot.press("left")
        await pilot.pause()
        assert client.follow_closed.wait(timeout=5), "leaving the screen must close the stream"
        assert isinstance(app.screen, PodScreen)


@pytest.mark.asyncio
async def test_a_log_that_cannot_be_read_says_why(state):
    class AngryClient(LoggingClient):
        def logs(self, *args, **kwargs):
            raise RuntimeError("container app is waiting to start")

    app = KdApp(client=AngryClient(), namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)

        assert "waiting to start" in painted(app.screen.query_one("#status"))
        assert not app.screen.following


def test_log_arguments_match_what_kubectl_expects():
    from kd.kube import KubectlClient

    client = KubectlClient()
    assert client.log_args("api", "api-1") == ["logs", "api-1", "-n", "api", "--tail=500"]
    assert client.log_args("api", "api-1", container="proxy", tail=10, previous=True) == [
        "logs",
        "api-1",
        "-n",
        "api",
        "--tail=10",
        "-c",
        "proxy",
        "--previous",
    ]
    assert "--follow" in client.log_args("api", "api-1", follow=True)


def test_container_names_come_from_the_spec():
    from kd.kube import pod_containers

    assert pod_containers(pod_json("p", ("app", "proxy"))) == ("app", "proxy")
    assert pod_containers({"status": {"containerStatuses": [{"name": "only"}]}}) == ("only",)
    assert pod_containers({}) == ()


class SlowToStartClient(LoggingClient):
    """follow_logs() blocks until the test lets it return, to open the race window wide."""

    def __init__(self):
        super().__init__()
        self.streams = []
        self.may_return = threading.Event()

    def follow_logs(self, context, namespace, pod, container=None, tail=500):
        self.follow_calls.append((pod, container))
        self.may_return.wait(timeout=5)
        stream = FakeStream(self)
        self.streams.append(stream)
        return stream


@pytest.mark.asyncio
async def test_a_stream_that_arrives_after_a_reload_is_stopped_not_stored(state):
    client = SlowToStartClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)
        screen = app.screen

        await pilot.press("f")
        await pilot.pause()
        while not client.follow_calls:
            await pilot.pause()

        # Turning following off lands while follow_logs() is still starting up, so the stream
        # that finally arrives belongs to a generation nobody is watching any more.
        await pilot.press("f")
        await pilot.pause()
        assert not screen.following

        client.may_return.set()
        for _ in range(30):
            await pilot.pause()

        assert len(client.streams) == 1, "following was switched off, so no second stream starts"
        assert client.streams[0].stopped.is_set(), (
            "a stream that arrives after its generation expired must be stopped, not stored"
        )
        assert screen.stream_handle is None


class EndingStreamClient(LoggingClient):
    def follow_logs(self, context, namespace, pod, container=None, tail=500):
        self.follow_calls.append((pod, container))
        return EndingStream()


class EndingStream:
    def __init__(self):
        self.stopped = threading.Event()

    def lines(self):
        yield "one last line\n"

    def stop(self):
        self.stopped.set()


@pytest.mark.asyncio
async def test_a_stream_that_ends_stops_claiming_to_follow(state):
    app = KdApp(client=EndingStreamClient(), namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)

        await pilot.press("f")
        await pilot.pause()
        await app.workers.wait_for_complete()
        for _ in range(5):
            await pilot.pause()

        screen = app.screen
        assert not screen.following
        assert "one last line" in painted(screen.query_one("#log"))
        assert "snapshot" in painted(screen.query_one("#logmode"))


class ChattyClient(LoggingClient):
    def follow_logs(self, context, namespace, pod, container=None, tail=500):
        self.follow_calls.append((pod, container))
        return ChattyStream(self)


class ChattyStream:
    def __init__(self, client):
        self.client = client
        self.stopped = threading.Event()

    def lines(self):
        for index in range(20000):
            if self.stopped.is_set():
                return
            yield f"line {index}\n"
        self.client.follow_closed.set()

    def stop(self):
        self.stopped.set()


@pytest.mark.asyncio
async def test_a_chatty_pod_cannot_grow_the_pending_buffer_without_bound(state):
    from kd.app import LOG_BUFFER

    client = ChattyClient()
    app = KdApp(client=client, namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)

        await pilot.press("f")
        await pilot.pause()
        assert client.follow_closed.wait(timeout=10)
        screen = app.screen

        assert len(screen.pending) <= LOG_BUFFER
        assert screen.query_one("#log").max_lines == LOG_BUFFER


@pytest.mark.asyncio
async def test_a_stream_that_will_not_start_reports_and_stops_following(state):
    class RefusingClient(LoggingClient):
        def follow_logs(self, *args, **kwargs):
            raise RuntimeError("pod has no container named app")

    app = KdApp(client=RefusingClient(), namespace="api", state=state)
    async with app.run_test(size=(160, 30)) as pilot:
        await open_logs(app, pilot)

        await pilot.press("f")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        assert not screen.following
        assert "no container named app" in painted(screen.query_one("#status"))
        assert screen.flush_timer is not None


def test_stopping_a_real_log_stream_kills_the_process():
    import os
    import subprocess
    import time

    from kd.kube import LogStream

    process = subprocess.Popen(
        ["/bin/sh", "-c", "while true; do echo tick; sleep 1; done"],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    stream = LogStream(process, lambda _: None)
    assert next(iter(stream.lines())).strip() == "tick"

    stream.stop()
    for _ in range(50):
        if process.poll() is not None:
            break
        time.sleep(0.1)

    assert process.poll() is not None, "stop() must kill the process, not just close the pipe"
    with pytest.raises(ProcessLookupError):
        os.killpg(os.getpgid(process.pid), 0)
