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

    monkeypatch.setattr(subprocess, "Popen", explode)
    with pytest.raises(KubectlError):
        client.contexts()


def test_run_turns_a_missing_binary_into_a_kubectl_error(monkeypatch):
    import subprocess

    from kd.kube import KubectlClient, KubectlError

    client = KubectlClient(binary="definitely-not-kubectl")

    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "Popen", missing)
    with pytest.raises(KubectlError, match="not found in PATH"):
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


def imaged_pod(image, ready=True, sidecar=None):
    containers = [
        {"name": "app", "ready": ready, "restartCount": 0, "image": image, "state": {"running": {}}}
    ]
    if sidecar:
        containers.append(
            {
                "name": "proxy",
                "ready": ready,
                "restartCount": 0,
                "image": sidecar,
                "state": {"running": {}},
            }
        )
    return {
        "kind": "Pod",
        "metadata": {"name": "p"},
        "spec": {"containers": [{"name": c["name"], "image": c["image"]} for c in containers]},
        "status": {"phase": "Running", "containerStatuses": containers},
    }


def test_short_image_drops_the_registry_path_and_shortens_digests():
    from kd.kube import short_image

    assert short_image("europe-docker.pkg.dev/acme/repo/app:1.42.0") == "app:1.42.0"
    assert short_image("app:1.42.0") == "app:1.42.0"
    assert short_image("acme/app@sha256:0123456789abcdef0123") == "app@0123456789ab"


def test_pods_are_grouped_by_the_images_they_actually_run():
    from kd.kube import group_by_image

    groups = group_by_image(
        [
            imaged_pod("acme/app:1.42.0"),
            imaged_pod("acme/app:1.42.0"),
            imaged_pod("acme/app:1.41.3", ready=False),
        ]
    )

    assert [group.images for group in groups] == [("acme/app:1.42.0",), ("acme/app:1.41.3",)]
    assert groups[0].stats.total == 2
    assert groups[0].stats.ready == 2
    assert groups[1].stats.not_ready == 1


def test_a_sidecar_makes_a_distinct_image_set():
    from kd.kube import group_by_image

    groups = group_by_image(
        [
            imaged_pod("acme/app:1.0"),
            imaged_pod("acme/app:1.0", sidecar="acme/proxy:2.1"),
        ]
    )

    assert len(groups) == 2
    assert ("acme/app:1.0", "acme/proxy:2.1") in [group.images for group in groups]


def test_running_images_win_over_the_spec():
    from kd.kube import pod_images

    pod = {
        "spec": {"containers": [{"name": "app", "image": "acme/app:latest"}]},
        "status": {"containerStatuses": [{"name": "app", "image": "acme/app:1.42.0"}]},
    }
    assert pod_images(pod) == ("acme/app:1.42.0",)

    pending = {"spec": {"containers": [{"name": "app", "image": "acme/app:1.42.0"}]}, "status": {}}
    assert pod_images(pending) == ("acme/app:1.42.0",)


def test_a_container_missing_from_the_status_is_taken_from_the_spec():
    from kd.kube import pod_images

    pod = {
        "spec": {
            "containers": [
                {"name": "app", "image": "acme/app:1.42.0"},
                {"name": "proxy", "image": "acme/proxy:2.1"},
            ]
        },
        "status": {"containerStatuses": [{"name": "app", "image": "acme/app:1.42.1"}]},
    }
    assert pod_images(pod) == ("acme/app:1.42.1", "acme/proxy:2.1")


def test_init_and_ephemeral_containers_do_not_split_a_rollout():
    from kd.kube import group_by_image

    plain = imaged_pod("acme/app:1.0")
    with_extras = imaged_pod("acme/app:1.0")
    with_extras["spec"]["initContainers"] = [{"name": "migrate", "image": "acme/migrate:9"}]
    with_extras["status"]["initContainerStatuses"] = [
        {"name": "migrate", "image": "acme/migrate:9"}
    ]
    with_extras["status"]["ephemeralContainerStatuses"] = [{"name": "debug", "image": "busybox:1"}]

    groups = group_by_image([plain, with_extras])
    assert len(groups) == 1
    assert groups[0].images == ("acme/app:1.0",)


def test_the_same_name_from_two_registries_stays_two_groups():
    from kd.kube import group_by_image

    groups = group_by_image([imaged_pod("registry-a/app:1.0"), imaged_pod("registry-b/app:1.0")])
    assert len(groups) == 2


def test_digests_sharing_a_prefix_stay_apart():
    from kd.kube import group_by_image

    first = "acme/app@sha256:0123456789abcdef" + "a" * 48
    second = "acme/app@sha256:0123456789abcdef" + "b" * 48
    groups = group_by_image([imaged_pod(first), imaged_pod(second)])
    assert len(groups) == 2


def test_an_empty_namespace_has_no_image_groups():
    from kd.kube import group_by_image

    assert group_by_image([]) == ()


def test_pod_age_survives_naive_and_malformed_timestamps():
    from datetime import UTC, datetime

    from kd.kube import pod_age

    now = datetime(2026, 8, 17, 12, 0, tzinfo=UTC)
    assert pod_age({"status": {"startTime": "2026-08-17T11:00:00+00:00"}}, now) == 3600
    assert pod_age({"status": {"startTime": "2026-08-17T11:00:00"}}, now) == 3600
    assert pod_age({"status": {"startTime": "not a date"}}, now) is None
    assert pod_age({"status": {"startTime": 12345}}, now) is None
    assert pod_age({}, now) is None


def test_readiness_counts_every_container_the_spec_asks_for():
    from kd.kube import pod_details

    pod = {
        "spec": {"containers": [{"name": "app"}, {"name": "proxy"}]},
        "status": {"containerStatuses": [{"name": "app", "ready": True}]},
    }
    assert pod_details([pod])[0].ready == "1/2"


def test_a_currently_terminated_container_reports_its_reason():
    from kd.kube import last_issue

    pod = {
        "status": {
            "containerStatuses": [
                {"state": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}}
            ]
        }
    }
    assert last_issue(pod) == "OOMKilled (137)"


def test_a_malformed_restart_count_does_not_break_the_pod_list():
    from kd.kube import pod_details, summarize_pods

    pod = {
        "spec": {"containers": [{"name": "app"}]},
        "status": {
            "phase": "Running",
            "containerStatuses": [{"name": "app", "ready": True, "restartCount": "many"}],
        },
    }
    assert pod_details([pod])[0].restarts == 0
    assert summarize_pods([pod]).restarts == 0


def test_pods_are_listed_even_when_the_metrics_api_is_missing(monkeypatch):
    from kd.kube import KubectlClient, KubectlError

    client = KubectlClient()
    pods_json = (
        '{"items": [{"kind": "Pod", "metadata": {"name": "api-1"}, '
        '"spec": {"containers": [{"name": "app", "image": "acme/app:1.0"}]}, '
        '"status": {"phase": "Running", "containerStatuses": '
        '[{"name": "app", "ready": true, "restartCount": 0, "image": "acme/app:1.0"}]}}]}'
    )

    def fake_run(args, context=None):
        if args[0] == "top":
            raise KubectlError("timed out after 30s")
        return StubProcess(stdout=pods_json)

    monkeypatch.setattr(client, "_run", fake_run)
    pods = client.pods("ctx", "api")

    assert len(pods) == 1
    assert pods[0].cpu is None


def test_unusable_top_output_is_ignored():
    from kd.kube import parse_usage

    assert parse_usage("") == {}
    assert parse_usage("error: Metrics API not available\n") == {}
    assert parse_usage("W0817 partial metrics returned for some pods\n") == {}
    assert parse_usage("api-1   12m   64Mi\n") == {"api-1": ("12m", "64Mi")}
    assert parse_usage("api-1   12m   64Mi\nerror: nope\n") == {"api-1": ("12m", "64Mi")}
