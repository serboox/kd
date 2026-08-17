from __future__ import annotations

import json
import re
import subprocess
import time
from collections import Counter
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

MAX_PARALLEL_CONTEXTS = 8


class KubectlError(RuntimeError):
    pass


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
class ContextReport:
    context: str
    pods: PodStats = field(default_factory=PodStats)
    counts: dict[str, int] = field(default_factory=dict)
    unavailable: tuple[str, ...] = ()
    error: str | None = None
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
        for container in pod.get("status", {}).get("containerStatuses") or []:
            stats.restarts += int(container.get("restartCount") or 0)
        stats.issues.update(_pod_issues(pod))
    return stats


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

    def _run(self, args: Sequence[str], context: str | None = None) -> subprocess.CompletedProcess:
        cmd = [self.binary]
        if self.kubeconfig:
            cmd += ["--kubeconfig", self.kubeconfig]
        if context:
            cmd += ["--context", context, "--request-timeout", f"{self.timeout}s"]
        cmd += list(args)
        try:
            return subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout + 10,
                check=False,
            )
        except FileNotFoundError as exc:
            raise KubectlError(f"{self.binary} not found in PATH") from exc
        except subprocess.TimeoutExpired as exc:
            raise KubectlError(f"timed out after {self.timeout}s") from exc
        except OSError as exc:
            raise KubectlError(f"cannot run {self.binary}: {exc}") from exc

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

        for context, outcome in self._map(self.namespaces, contexts):
            if isinstance(outcome, Exception):
                errors[context] = str(outcome)
                continue
            for namespace in outcome:
                found.setdefault(namespace, []).append(context)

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

        for kind, payload in self._map(fetch, self.kinds):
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
            unavailable=tuple(unavailable),
        )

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


def _clean_error(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else ""
