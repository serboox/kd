from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime

# Every kubectl call against GKE forks a gcloud auth helper, so keep the fan-out modest.
MAX_PARALLEL_CONTEXTS = 4
DEFAULT_TAIL = 500


class KubectlError(RuntimeError):
    pass


class LogStream:
    """A running `kubectl logs --follow`, stoppable from the thread that did not start it."""

    def __init__(self, process: subprocess.Popen, forget) -> None:
        self.process = process
        self._forget = forget
        self._stopped = False

    def lines(self) -> Iterator[str]:
        try:
            if self.process.stdout is not None:
                yield from self.process.stdout
        finally:
            self.stop()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        _kill(self.process)
        self._forget(self.process)


class AuthExpired(KubectlError):
    """Cloud credentials are gone. Retrying only spawns more auth helpers, so kd must stop."""


# Saying "the login is gone" outright. A broken or missing auth plugin says something else.
CREDENTIAL_MARKERS = (
    "gcloud auth login",
    "you do not currently have an active account",
    "reauthentication failed",
    "reauthentication required",
    "invalid_grant",
    "invalid_rapt",
    "default credentials were not found",
    "could not find default credentials",
    "credentials have expired",
)

# Only a credential marker turns these into a verdict; alone they can mean a mangled plugin.
PLUGIN_MARKERS = (
    "gke-gcloud-auth-plugin",
    "getting credentials: exec",
)

AUTH_ADVICE = "cloud credentials expired — run `gcloud auth login`, then start kd again"


def auth_expired(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in CREDENTIAL_MARKERS) and any(
        marker in lowered for marker in PLUGIN_MARKERS
    )


@dataclass(frozen=True)
class ResourceKind:
    arg: str
    kind: str
    label: str


POD_KIND = ResourceKind("pods", "Pod", "Pods")

RESOURCE_KINDS: tuple[ResourceKind, ...] = (
    ResourceKind("deployments", "Deployment", "Deployments"),
    ResourceKind("rollouts.argoproj.io", "Rollout", "Rollouts"),
    ResourceKind("statefulsets", "StatefulSet", "StatefulSets"),
    ResourceKind("daemonsets", "DaemonSet", "DaemonSets"),
    ResourceKind("replicasets", "ReplicaSet", "ReplicaSets"),
    ResourceKind("jobs", "Job", "Jobs"),
    ResourceKind("cronjobs", "CronJob", "CronJobs"),
    ResourceKind("configmaps", "ConfigMap", "ConfigMaps"),
    ResourceKind("secrets", "Secret", "Secrets"),
    ResourceKind("services", "Service", "Services"),
    ResourceKind("ingresses", "Ingress", "Ingresses"),
    ResourceKind("persistentvolumeclaims", "PersistentVolumeClaim", "PVCs"),
    ResourceKind("horizontalpodautoscalers", "HorizontalPodAutoscaler", "HPAs"),
    ResourceKind("serviceaccounts", "ServiceAccount", "ServiceAccounts"),
)

ALL_KINDS: tuple[ResourceKind, ...] = (POD_KIND, *RESOURCE_KINDS)


@dataclass
class PodStats:
    total: int = 0
    ready: int = 0
    not_ready: int = 0
    pending: int = 0
    succeeded: int = 0
    failed: int = 0
    terminating: int = 0
    unknown: int = 0
    restarts: int = 0
    issues: Counter[str] = field(default_factory=Counter)

    @property
    def alive(self) -> int:
        return self.ready

    @property
    def broken(self) -> int:
        return self.failed + self.unknown + self.not_ready


@dataclass
class PodDetail:
    name: str
    ready: str
    status: str
    restarts: int
    last_issue: str | None
    age_seconds: float | None
    cpu: str | None
    memory: str | None
    node: str
    images: tuple[str, ...]
    containers: tuple[str, ...]
    healthy: bool


@dataclass
class ImageGroup:
    images: tuple[str, ...]
    stats: PodStats


@dataclass
class ContextReport:
    context: str
    pods: PodStats = field(default_factory=PodStats)
    counts: dict[str, int] = field(default_factory=dict)
    images: tuple[ImageGroup, ...] = ()
    unavailable: tuple[str, ...] = ()
    error: str | None = None
    hopeless: bool = False
    updated_at: float = field(default_factory=time.monotonic)


@dataclass
class NamespaceEntry:
    name: str
    contexts: tuple[str, ...]


@dataclass
class Inventory:
    namespaces: tuple[NamespaceEntry, ...]
    errors: dict[str, str]

    def contexts_with(self, namespace: str) -> tuple[str, ...]:
        for entry in self.namespaces:
            if entry.name == namespace:
                return entry.contexts
        return ()


def short_context(context: str) -> str:
    """Human-sized label for a verbose provider-generated context name."""
    tail = context.rsplit("_", 1)[-1] if "_" in context else context
    return tail or context


def classify_pod(pod: dict) -> str:
    if pod.get("metadata", {}).get("deletionTimestamp"):
        return "terminating"

    status = pod.get("status", {})
    phase = status.get("phase")
    if phase == "Succeeded":
        return "succeeded"
    if phase == "Failed":
        return "failed"
    if phase == "Pending":
        return "pending"
    if phase == "Running":
        containers = status.get("containerStatuses") or []
        if containers and all(c.get("ready") for c in containers):
            return "ready"
        return "not_ready"
    return "unknown"


def _pod_issues(pod: dict) -> Iterable[str]:
    status = pod.get("status", {})
    containers = (status.get("containerStatuses") or []) + (
        status.get("initContainerStatuses") or []
    )
    for container in containers:
        state = container.get("state") or {}
        waiting = state.get("waiting") or {}
        reason = waiting.get("reason")
        if reason and reason not in ("ContainerCreating", "PodInitializing"):
            yield reason
        terminated = state.get("terminated") or {}
        if terminated.get("exitCode"):
            yield terminated.get("reason") or "Error"


def summarize_pods(items: Sequence[dict]) -> PodStats:
    stats = PodStats(total=len(items))
    for pod in items:
        bucket = classify_pod(pod)
        setattr(stats, bucket, getattr(stats, bucket) + 1)
        stats.restarts += _restarts(pod.get("status", {}).get("containerStatuses") or [])
        stats.issues.update(_pod_issues(pod))
    return stats


def short_image(image: str) -> str:
    """Drop the registry path: `eu.pkg.dev/proj/repo/app:1.2.3` reads as `app:1.2.3`."""
    name = image.rsplit("/", 1)[-1]
    if "@sha256:" in name:
        repository, digest = name.split("@sha256:", 1)
        return f"{repository}@{digest[:12]}"
    return name


def pod_containers(pod: dict) -> tuple[str, ...]:
    """Container names in spec order, which is the order kubectl logs expects."""
    named = [
        container.get("name")
        for container in pod.get("spec", {}).get("containers") or []
        if container.get("name")
    ]
    if named:
        return tuple(named)
    return tuple(
        container.get("name")
        for container in pod.get("status", {}).get("containerStatuses") or []
        if container.get("name")
    )


def pod_images(pod: dict) -> tuple[str, ...]:
    """Full images of the pod's normal containers; a running image wins over the spec.

    Init and ephemeral containers are left out on purpose: they are scaffolding and debug
    shells, and folding them in would split a healthy rollout into phantom versions.
    """
    images = {
        container.get("name"): container.get("image")
        for container in pod.get("spec", {}).get("containers") or []
    }
    for status in pod.get("status", {}).get("containerStatuses") or []:
        if status.get("image"):
            images[status.get("name")] = status["image"]
    return tuple(sorted({image for image in images.values() if image}))


def group_by_image(items: Sequence[dict]) -> tuple[ImageGroup, ...]:
    buckets: dict[tuple[str, ...], list[dict]] = {}
    for pod in items:
        buckets.setdefault(pod_images(pod), []).append(pod)
    groups = [
        ImageGroup(images=images, stats=summarize_pods(pods)) for images, pods in buckets.items()
    ]
    groups.sort(key=lambda group: (-group.stats.total, group.images))
    return tuple(groups)


WAITING_NOISE = ("ContainerCreating", "PodInitializing")


def pod_status(pod: dict) -> tuple[str, bool]:
    """A kubectl-style status word plus whether the pod counts as healthy."""
    if pod.get("metadata", {}).get("deletionTimestamp"):
        return "Terminating", False

    status = pod.get("status", {})
    containers = status.get("containerStatuses") or []
    for container in containers:
        waiting = (container.get("state") or {}).get("waiting") or {}
        reason = waiting.get("reason")
        if reason and reason not in WAITING_NOISE:
            return reason, False

    phase = status.get("phase") or "Unknown"
    if phase == "Running":
        if containers and all(container.get("ready") for container in containers):
            return "Running", True
        return "NotReady", False
    return phase, phase == "Succeeded"


def pod_age(pod: dict, now: datetime | None = None) -> float | None:
    started = pod.get("status", {}).get("startTime") or pod.get("metadata", {}).get(
        "creationTimestamp"
    )
    try:
        stamp = datetime.fromisoformat(started)
    except (TypeError, ValueError):
        return None
    return max(0.0, (_utc(now or datetime.now(UTC)) - _utc(stamp)).total_seconds())


def _utc(stamp: datetime) -> datetime:
    """Kubernetes stamps are UTC; a naive one is read as UTC rather than crashing the screen."""
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)


def last_issue(pod: dict) -> str | None:
    """Why a container died, which is what a restart count leaves unsaid."""
    for container in pod.get("status", {}).get("containerStatuses") or []:
        for state in (container.get("state"), container.get("lastState")):
            terminated = (state or {}).get("terminated") or {}
            reason = terminated.get("reason")
            if reason:
                exit_code = terminated.get("exitCode")
                return f"{reason} ({exit_code})" if exit_code is not None else reason
    return None


def _restarts(containers: Sequence[dict]) -> int:
    total = 0
    for container in containers:
        try:
            total += int(container.get("restartCount") or 0)
        except (TypeError, ValueError):
            continue
    return total


QUANTITY = re.compile(r"^\d+(\.\d+)?(m|n|u|Ki|Mi|Gi|Ti|Pi|k|M|G|T|P)?$")


def parse_usage(text: str) -> dict[str, tuple[str, str]]:
    """Rows of `kubectl top pods --no-headers`: name, cpu, memory.

    Warnings and errors share the stream with the rows, so only quantity-shaped pairs count.
    """
    usage: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and QUANTITY.match(parts[1]) and QUANTITY.match(parts[2]):
            usage[parts[0]] = (parts[1], parts[2])
    return usage


def pod_details(
    items: Sequence[dict],
    usage: dict[str, tuple[str, str]] | None = None,
    now: datetime | None = None,
) -> tuple[PodDetail, ...]:
    usage = usage or {}
    details = []
    for pod in items:
        containers = pod.get("status", {}).get("containerStatuses") or []
        wanted = len(pod.get("spec", {}).get("containers") or []) or len(containers)
        ready = sum(1 for container in containers if container.get("ready"))
        status, healthy = pod_status(pod)
        name = pod.get("metadata", {}).get("name", "")
        cpu, memory = usage.get(name, (None, None))
        details.append(
            PodDetail(
                name=name,
                ready=f"{ready}/{wanted}",
                status=status,
                restarts=_restarts(containers),
                last_issue=last_issue(pod),
                age_seconds=pod_age(pod, now),
                cpu=cpu,
                memory=memory,
                node=pod.get("spec", {}).get("nodeName") or "",
                images=pod_images(pod),
                containers=pod_containers(pod),
                healthy=healthy,
            )
        )
    details.sort(key=lambda detail: (detail.healthy, detail.name))
    return tuple(details)


def count_items(payload: dict, kinds: Sequence[ResourceKind]) -> tuple[dict[str, int], list[dict]]:
    counts = {kind.kind: 0 for kind in kinds}
    pods: list[dict] = []
    for item in payload.get("items") or []:
        kind = item.get("kind")
        if kind in counts:
            counts[kind] += 1
        if kind == POD_KIND.kind:
            pods.append(item)
    return counts, pods


class KubectlClient:
    def __init__(
        self,
        kubeconfig: str | None = None,
        timeout: int = 30,
        binary: str = "kubectl",
        kinds: Sequence[ResourceKind] = ALL_KINDS,
    ) -> None:
        self.kubeconfig = kubeconfig
        self.timeout = timeout
        self.binary = binary
        self.kinds = tuple(kinds)
        self._supported: dict[str, tuple[ResourceKind, ...]] = {}
        self._metricless: set[str] = set()
        self._running: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def _run(self, args: Sequence[str], context: str | None = None) -> subprocess.CompletedProcess:
        cmd = [self.binary]
        if self.kubeconfig:
            cmd += ["--kubeconfig", self.kubeconfig]
        if context:
            cmd += ["--context", context, "--request-timeout", f"{self.timeout}s"]
        cmd += list(args)
        process = self._spawn(args, context)
        with self._lock:
            self._running.add(process)
        try:
            stdout, stderr = process.communicate(timeout=self.timeout + 10)
        except subprocess.TimeoutExpired as exc:
            _kill(process)
            raise KubectlError(f"timed out after {self.timeout}s") from exc
        finally:
            with self._lock:
                self._running.discard(process)

        if process.returncode != 0 and auth_expired(stderr):
            raise AuthExpired(AUTH_ADVICE)
        return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)

    def _spawn(self, args: Sequence[str], context: str | None = None) -> subprocess.Popen:
        cmd = [self.binary]
        if self.kubeconfig:
            cmd += ["--kubeconfig", self.kubeconfig]
        if context:
            cmd += ["--context", context, "--request-timeout", f"{self.timeout}s"]
        cmd += list(args)
        try:
            process = subprocess.Popen(  # noqa: S603 - cmd is built from our own arguments
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise KubectlError(f"{self.binary} not found in PATH") from exc
        except OSError as exc:
            raise KubectlError(f"cannot run {self.binary}: {exc}") from exc
        with self._lock:
            self._running.add(process)
        return process

    def terminate_all(self) -> None:
        """Kill what is still running, auth helpers included: they live in our process group."""
        with self._lock:
            running = list(self._running)
            self._running.clear()
        for process in running:
            _kill(process)

    def contexts(self) -> list[str]:
        result = self._run(["config", "get-contexts", "-o", "name"])
        if result.returncode != 0:
            raise KubectlError(_clean_error(result.stderr) or "cannot read kube contexts")
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def current_context(self) -> str | None:
        result = self._run(["config", "current-context"])
        return result.stdout.strip() or None if result.returncode == 0 else None

    def namespaces(self, context: str) -> list[str]:
        result = self._run(["get", "namespaces", "-o", "json"], context=context)
        if result.returncode != 0:
            raise KubectlError(_clean_error(result.stderr) or "cannot list namespaces")
        payload = _parse_json(result.stdout)
        return sorted(item.get("metadata", {}).get("name", "") for item in payload.get("items", []))

    def inventory(self, contexts: Sequence[str]) -> Inventory:
        found: dict[str, list[str]] = {}
        errors: dict[str, str] = {}

        logged_out = 0
        for context, outcome in self._map(self.namespaces, contexts):
            if isinstance(outcome, Exception):
                errors[context] = str(outcome)
                logged_out += isinstance(outcome, AuthExpired)
                continue
            for namespace in outcome:
                found.setdefault(namespace, []).append(context)

        if contexts and logged_out == len(contexts):
            raise AuthExpired(AUTH_ADVICE)

        entries = tuple(
            NamespaceEntry(name=name, contexts=tuple(sorted(ctxs)))
            for name, ctxs in sorted(found.items())
        )
        return Inventory(namespaces=entries, errors=errors)

    def supported_kinds(self, context: str) -> tuple[ResourceKind, ...]:
        """Kinds the cluster actually serves, so absent CRDs never force the slow fallback."""
        cached = self._supported.get(context)
        if cached is not None:
            return cached

        result = self._run(["api-resources", "--verbs=list", "-o", "name"], context=context)
        if result.returncode != 0:
            return self.kinds

        served = set()
        for line in result.stdout.splitlines():
            name = line.strip().lower()
            if name:
                served.add(name)
                served.add(name.split(".", 1)[0])
        supported = tuple(kind for kind in self.kinds if kind.arg.lower() in served)
        self._supported[context] = supported or self.kinds
        return self._supported[context]

    def report(self, context: str, namespace: str) -> ContextReport:
        kinds = self.supported_kinds(context)
        missing = tuple(kind.label for kind in self.kinds if kind not in kinds)
        args = ["get", ",".join(kind.arg for kind in kinds), "-n", namespace, "-o", "json"]
        result = self._run(args, context=context)
        payload = _try_parse_json(result.stdout)
        if payload is not None and (result.returncode == 0 or payload.get("items") is not None):
            counts, pods = count_items(payload, kinds)
            denied = _unavailable_kinds(result.stderr, kinds)
            for kind in kinds:
                if kind.label in denied:
                    counts.pop(kind.kind, None)
            return ContextReport(
                context=context,
                pods=summarize_pods(pods),
                counts=counts,
                images=group_by_image(pods),
                unavailable=missing + denied,
                error=None,
            )
        return self._report_per_kind(context, namespace, _clean_error(result.stderr))

    def _report_per_kind(self, context: str, namespace: str, hint: str) -> ContextReport:
        counts: dict[str, int] = {}
        unavailable: list[str] = []
        pods: list[dict] = []

        def fetch(kind: ResourceKind) -> dict | None:
            result = self._run(
                ["get", kind.arg, "-n", namespace, "-o", "json"],
                context=context,
            )
            payload = _try_parse_json(result.stdout)
            return payload if result.returncode == 0 else None

        outcomes = self._map(fetch, self.kinds)
        if any(isinstance(payload, AuthExpired) for _, payload in outcomes):
            return ContextReport(context=context, error=AUTH_ADVICE, hopeless=True)

        for kind, payload in outcomes:
            if not isinstance(payload, dict):
                unavailable.append(kind.label)
                continue
            items = payload.get("items") or []
            counts[kind.kind] = len(items)
            if kind.kind == POD_KIND.kind:
                pods = items

        if len(unavailable) == len(self.kinds):
            return ContextReport(context=context, error=hint or "no resources readable")
        return ContextReport(
            context=context,
            pods=summarize_pods(pods),
            counts=counts,
            images=group_by_image(pods),
            unavailable=tuple(unavailable),
        )

    def pods(self, context: str, namespace: str) -> tuple[PodDetail, ...]:
        """Per-pod detail for one namespace, with usage when the cluster serves metrics."""
        result = self._run(["get", "pods", "-n", namespace, "-o", "json"], context=context)
        payload = _try_parse_json(result.stdout)
        if payload is None:
            raise KubectlError(_clean_error(result.stderr) or "cannot list pods")

        return pod_details(payload.get("items") or [], self._usage(context, namespace))

    def _usage(self, context: str, namespace: str) -> dict[str, tuple[str, str]]:
        """Ask for metrics once per context. An empty namespace is no verdict on the metrics API."""
        if context in self._metricless:
            return {}
        try:
            top = self._run(["top", "pods", "-n", namespace, "--no-headers"], context=context)
        except AuthExpired:
            raise
        except KubectlError:
            self._metricless.add(context)
            return {}
        if top.returncode != 0:
            self._metricless.add(context)
            return {}
        return parse_usage(top.stdout)

    def log_args(
        self,
        namespace: str,
        pod: str,
        container: str | None = None,
        tail: int = DEFAULT_TAIL,
        previous: bool = False,
        follow: bool = False,
    ) -> list[str]:
        args = ["logs", pod, "-n", namespace, f"--tail={tail}"]
        if container:
            args += ["-c", container]
        if previous:
            args.append("--previous")
        if follow:
            args.append("--follow")
        return args

    def logs(
        self,
        context: str,
        namespace: str,
        pod: str,
        container: str | None = None,
        tail: int = DEFAULT_TAIL,
        previous: bool = False,
    ) -> str:
        args = self.log_args(namespace, pod, container, tail, previous)
        result = self._run(args, context=context)
        if result.returncode != 0:
            raise KubectlError(_clean_error(result.stderr) or "cannot read logs")
        return result.stdout

    def follow_logs(
        self,
        context: str,
        namespace: str,
        pod: str,
        container: str | None = None,
        tail: int = DEFAULT_TAIL,
    ) -> LogStream:
        """A live log with a handle to stop it; a reader thread cannot be cancelled from outside."""
        args = self.log_args(namespace, pod, container, tail, follow=True)
        return LogStream(self._spawn(args, context=context), self._forget)

    def _forget(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._running.discard(process)

    def reports(self, contexts: Sequence[str], namespace: str) -> list[ContextReport]:
        def build(context: str) -> ContextReport:
            return self.report(context, namespace)

        return [
            outcome
            if isinstance(outcome, ContextReport)
            else ContextReport(context=context, error=str(outcome))
            for context, outcome in self._map(build, contexts)
        ]

    def _map(self, func, items: Sequence) -> list[tuple]:
        """Run func over items in parallel; a failing item yields its exception, not a crash."""
        if not items:
            return []

        def guarded(item):
            try:
                return func(item)
            except Exception as exc:  # noqa: BLE001 - one bad context must not sink the scan
                return exc

        workers = min(len(items), MAX_PARALLEL_CONTEXTS)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(guarded, items))
        return list(zip(items, outcomes, strict=True))


def _parse_json(text: str) -> dict:
    payload = _try_parse_json(text)
    if payload is None:
        raise KubectlError("kubectl returned unparsable output")
    return payload


def _try_parse_json(text: str) -> dict | None:
    text = text.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _unavailable_kinds(stderr: str, kinds: Sequence[ResourceKind]) -> tuple[str, ...]:
    lowered = stderr.lower()
    if not lowered:
        return ()
    return tuple(kind.label for kind in kinds if re.search(rf"\b{re.escape(kind.arg)}\b", lowered))


def _kill(process: subprocess.Popen) -> None:
    """Kill the whole group, or a kubectl dies while its gcloud helper keeps burning CPU."""
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.communicate(timeout=5)


def _clean_error(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else ""
