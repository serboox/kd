# kd

A k9s-flavoured TUI that answers one question well: **where does this namespace live, and how is it doing there?**

Pick a namespace once — from the union of namespaces of every context in your kubeconfig — and `kd`
walks all contexts in parallel. Each context that has the namespace gets its own block with pod
health (alive / not ready / pending / dead / terminating, restarts, container issues) and counts of
deployments, replicasets, statefulsets, daemonsets, jobs, cronjobs, configmaps, secrets, services,
ingresses, PVCs, HPAs and service accounts. Contexts without the namespace are simply not shown.

Everything is read-only: `kd` never writes to a cluster.

## Install

```bash
uv sync
uv run kd
```

Or as a tool:

```bash
uv tool install .
kd
```

## Usage

```
kd                          # namespace picker across every context
kd -n api                   # jump straight into a namespace
kd -c ctx-a -c ctx-b        # limit the scan to a few contexts
kd --kubeconfig ~/.kube/alt --timeout 15
```

Keys: type to filter, `Enter` to open, `Esc` to go back, `r` to refresh, `q` to quit.

## Requirements

`kubectl` in `PATH`, already authenticated against the contexts you care about (for GKE that means a
working `gke-gcloud-auth-plugin`). Unreachable contexts are reported in the status line instead of
breaking the scan.

## Development

```bash
uv run pytest
uv run ruff check
```
