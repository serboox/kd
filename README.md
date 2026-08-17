# kd

A k9s-flavoured TUI that answers one question well: **where does this namespace live, and how is it doing there?**

Pick a namespace once — from the union of namespaces of every context in your kubeconfig — and `kd`
walks all contexts in parallel. Each context that has the namespace gets its own block with pod
health (alive / not ready / pending / dead / terminating, restarts, container issues) and counts of
deployments, rollouts, replicasets, statefulsets, daemonsets, jobs, cronjobs, configmaps, secrets,
services, ingresses, PVCs, HPAs and service accounts. Contexts without the namespace are simply not
shown. Each context refreshes on its own, so a slow cluster never holds up the rest.

Everything is read-only: `kd` never writes to a cluster.

The palette follows the Kubernetes brand blue (#326CE5).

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

### Keys

Namespace picker: type to filter, `↑`/`↓`/`PgUp`/`PgDn`/`Home`/`End` to move the selection while the
filter keeps your typing, `Enter` to open, `r` to rescan, `Esc` to quit.

Report screen: `↑`/`↓` walk the context blocks, `Space` or `Enter` folds the focused one down to a
single health line, `r` refreshes just that context, `R` refreshes all of them, `i` cycles the
auto-refresh interval (30s by default, then 60s, 5m, off, 5s, 10s), `Esc` goes back, `q` quits.

Each block carries its own age (`updated 12s ago`) in its bottom border and the status line carries
the age of the last refresh across the screen. A context whose pods are not coming up — anything not
ready, failed, unknown, or with container issues — is bordered red; a context still settling
(pending or terminating pods) is bordered amber.

Folded blocks are remembered per namespace in `${XDG_CONFIG_HOME:-~/.config}/kd/state.json`, so the
contexts you do not care about stay out of the way between runs.

## Requirements

`kubectl` in `PATH`, already authenticated against the contexts you care about (for GKE that means a
working `gke-gcloud-auth-plugin`). Unreachable contexts are reported in the status line instead of
breaking the scan.

## Development

```bash
uv run pytest
uv run ruff check
```
