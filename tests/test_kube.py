import pytest

from kd.kube import (
    ALL_KINDS,
    _unavailable_kinds,
    classify_pod,
    count_items,
    short_context,
    summarize_pods,
)


def pod(phase="Running", ready=True, deleted=False, restarts=0, waiting=None):
    item = {
        "kind": "Pod",
        "metadata": {"name": "p"},
        "status": {
            "phase": phase,
            "containerStatuses": [
                {
                    "ready": ready,
                    "restartCount": restarts,
                    "state": {"waiting": {"reason": waiting}} if waiting else {"running": {}},
                }
            ],
        },
    }
    if deleted:
        item["metadata"]["deletionTimestamp"] = "2026-01-01T00:00:00Z"
    return item


def test_classify_pod_buckets():
    assert classify_pod(pod()) == "ready"
    assert classify_pod(pod(ready=False)) == "not_ready"
    assert classify_pod(pod(phase="Pending", ready=False)) == "pending"
    assert classify_pod(pod(phase="Failed")) == "failed"
    assert classify_pod(pod(phase="Succeeded")) == "succeeded"
    assert classify_pod(pod(deleted=True)) == "terminating"
    assert classify_pod({"status": {"phase": "Unknown"}}) == "unknown"


def test_classify_pod_without_container_statuses_is_not_ready():
    assert classify_pod({"status": {"phase": "Running"}}) == "not_ready"


def test_summarize_pods_aggregates_counts_restarts_and_issues():
    stats = summarize_pods(
        [
            pod(),
            pod(ready=False, restarts=3, waiting="CrashLoopBackOff"),
            pod(phase="Failed"),
            pod(ready=False, waiting="ContainerCreating"),
        ]
    )
    assert stats.total == 4
    assert stats.ready == 1
    assert stats.not_ready == 2
    assert stats.failed == 1
    assert stats.restarts == 3
    assert stats.alive == 1
    assert stats.broken == 3
    assert stats.issues["CrashLoopBackOff"] == 1
    assert "ContainerCreating" not in stats.issues


def test_count_items_counts_known_kinds_and_keeps_zero_defaults():
    payload = {
        "items": [
            {"kind": "Pod"},
            {"kind": "Pod"},
            {"kind": "ConfigMap"},
            {"kind": "SomethingElse"},
        ]
    }
    counts, pods = count_items(payload, ALL_KINDS)
    assert counts["Pod"] == 2
    assert counts["ConfigMap"] == 1
    assert counts["Deployment"] == 0
    assert "SomethingElse" not in counts
    assert len(pods) == 2


def test_unavailable_kinds_matches_whole_words_only():
    stderr = 'error: the server doesn\'t have a resource type "cronjobs"'
    assert _unavailable_kinds(stderr, ALL_KINDS) == ("CronJobs",)


def test_short_context_strips_provider_prefix():
    assert short_context("gke_acme-prod_europe-west4_ams-prod-gcp") == "ams-prod-gcp"
    assert short_context("minikube") == "minikube"


class StubProcess:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_report_falls_back_to_per_kind_when_the_combined_call_dies(monkeypatch):
    from kd.kube import KubectlClient, ResourceKind

    kinds = (ResourceKind("pods", "Pod", "Pods"), ResourceKind("ingresses", "Ingress", "Ingresses"))
    client = KubectlClient(kinds=kinds)
    calls = []

    def fake_run(args, context=None):
        calls.append(list(args))
        if args[0] == "api-resources":
            return StubProcess(stdout="pods\ningresses.networking.k8s.io\n")
        resource = args[1]
        if "," in resource:
            return StubProcess(stderr="error: unable to retrieve the complete list", returncode=1)
        if resource == "pods":
            body = '{"items": [{"kind": "Pod", "status": {"phase": "Running"}}]}'
            return StubProcess(stdout=body)
        return StubProcess(stderr="the server doesn't have a resource type", returncode=1)

    monkeypatch.setattr(client, "_run", fake_run)
    report = client.report("ctx", "api")

    assert report.error is None
    assert report.counts["Pod"] == 1
    assert report.unavailable == ("Ingresses",)
    assert calls[1][1] == "pods,ingresses"


def test_report_reports_error_when_nothing_is_readable(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()
    monkeypatch.setattr(
        client,
        "_run",
        lambda args, context=None: StubProcess(stderr="Unauthorized", returncode=1),
    )
    report = client.report("ctx", "api")

    assert report.error == "Unauthorized"


def test_run_turns_os_errors_into_kubectl_errors(monkeypatch):
    import subprocess

    from kd.kube import KubectlClient, KubectlError

    client = KubectlClient()

    def explode(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(subprocess, "run", explode)
    with pytest.raises(KubectlError):
        client.contexts()


def test_inventory_keeps_results_of_healthy_contexts_when_one_context_explodes(monkeypatch):
    from kd.kube import KubectlClient

    client = KubectlClient()

    def namespaces(context):
        if context == "bad":
            raise RuntimeError("boom")
        return ["api"]

    monkeypatch.setattr(client, "namespaces", namespaces)
    inventory = client.inventory(["good", "bad"])

    assert inventory.contexts_with("api") == ("good",)
    assert "boom" in inventory.errors["bad"]


def test_report_skips_kinds_the_cluster_does_not_serve(monkeypatch):
    from kd.kube import KubectlClient, ResourceKind

    kinds = (
        ResourceKind("pods", "Pod", "Pods"),
        ResourceKind("rollouts.argoproj.io", "Rollout", "Rollouts"),
    )
    client = KubectlClient(kinds=kinds)
    calls = []

    def fake_run(args, context=None):
        calls.append(list(args))
        if args[0] == "api-resources":
            return StubProcess(stdout="pods\n")
        return StubProcess(stdout='{"items": [{"kind": "Pod", "status": {"phase": "Running"}}]}')

    monkeypatch.setattr(client, "_run", fake_run)
    report = client.report("ctx", "api")

    assert calls[1][1] == "pods"
    assert report.unavailable == ("Rollouts",)
    assert "Rollout" not in report.counts

    client.report("ctx", "api")
    assert [call[0] for call in calls].count("api-resources") == 1


def test_a_kind_the_rbac_denies_is_reported_as_unavailable_not_as_zero(monkeypatch):
    from kd.kube import KubectlClient, ResourceKind

    kinds = (
        ResourceKind("pods", "Pod", "Pods"),
        ResourceKind("secrets", "Secret", "Secrets"),
    )
    client = KubectlClient(kinds=kinds)

    def fake_run(args, context=None):
        if args[0] == "api-resources":
            return StubProcess(stdout="pods\nsecrets\n")
        body = '{"items": [{"kind": "Pod", "status": {"phase": "Running"}}]}'
        return StubProcess(
            stdout=body,
            stderr='secrets is forbidden: User cannot list resource "secrets"',
            returncode=1,
        )

    monkeypatch.setattr(client, "_run", fake_run)
    report = client.report("ctx", "api")

    assert report.unavailable == ("Secrets",)
    assert "Secret" not in report.counts
    assert report.counts["Pod"] == 1
