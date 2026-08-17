# kd

A k9s-flavoured terminal dashboard that answers one question well: **where does this namespace live,
and how is it doing there?**

Pick a namespace once — from the union of namespaces of every context in your kubeconfig — and `kd`
gives each context that has it its own block: pod health (alive / not ready / pending / dead /
terminating, restarts, container issues) and counts of deployments, rollouts, replicasets,
statefulsets, daemonsets, jobs, cronjobs, configmaps, secrets, services, ingresses, PVCs, HPAs and
service accounts. Contexts without the namespace are simply not shown. Each context refreshes on its
own, so a slow cluster never holds up the rest.

Everything is read-only: `kd` never writes to a cluster.

```
⎈ payments                                 ● 2 healthy  ● 1 down     ⎈ theme plain ▼    30s ▼
╭─ ● ams-prod ▾ ───────────────────────────────────────────────────────────────────────────────╮
│ pods  22  ·  ● 22 alive                                                                      │
│                                                                                              │
│ Deployments       3   Rollouts          1   StatefulSets      0   DaemonSets        0        │
│ ReplicaSets      11   Jobs              4   CronJobs          2   ConfigMaps       12        │
│ Secrets           9   Services          1   Ingresses         1   PVCs              0        │
│ HPAs              1   ServiceAccounts   1                                                    │
╰──────────────────────────── gke_acme-prod_europe-west4_ams-prod  ·  3s ago ──────────────────╯
╭─ ● dal-prod ▾ ───────────────────────────────────────────────────────────────────────────────╮
│ pods  7  ·  ● 6 alive  ·  ● 1 not ready                                                      │
│ ▲ CrashLoopBackOff ×1                                                                        │
│                                                                                              │
│ Deployments       2   Rollouts          0   StatefulSets      1   DaemonSets        0        │
╰──────────────────────────── gke_acme-prod_us-central1_dal-prod  ·  4s ago ───────────────────╯
╭─ ● ams-qa ▸ ─────────────────────────────────────────────────────────────────────────────────╮
│ pods  2  ·  ● 2 alive                                                                        │
╰──────────────────────────── gke_acme-qa_europe-west4_ams-qa  ·  2m ago ──────────────────────╯
 3 contexts with payments │ auto-refresh 30s │ updated 3s ago │ ▸ 1 folded (not refreshed)
```

## Install

With [mise](https://mise.jdx.dev):

```bash
mise run install
mise run run
```

With uv directly:

```bash
uv sync
uv run kd
```

Or as a standalone tool:

```bash
uv tool install .
kd
```

## Usage

```
kd                          # namespace picker across every context
kd -n payments              # jump straight into a namespace
kd -c ctx-a -c ctx-b        # limit the scan to a few contexts
kd --kubeconfig ~/.kube/alt --timeout 15
```

### Keys

**Namespace picker** — type to filter; `↑` `↓` `PgUp` `PgDn` `Home` `End` move the selection while
the filter keeps your typing; `Enter` opens; `Ctrl+R` rescans; `Esc` quits.

**Report screen** — `↑` `↓` walk the context blocks; `Space` or `Enter` folds the focused one down to
a single health line; `r` refreshes just that context; `R` refreshes every unfolded one; `i` cycles
the auto-refresh interval; `Esc` goes back; `q` quits.

`Ctrl+T` cycles the colour theme anywhere in the app.

### Refreshing

The report screen auto-refreshes every 30s by default. The interval is a visible control in the
header (`off`, `5s`, `10s`, `30s`, `1m`, `5m`) — pick it with the mouse, cycle it with `i`, and `kd`
remembers the choice next time.

**Folded contexts are never refreshed** — that is the point of folding them. A folded block keeps
showing its last reading and the age of it; unfolding one refreshes it immediately, and `r` on a
folded block still refreshes it on demand.

Each block carries its own age (`updated 12s ago`) in its bottom border; the status line carries the
age of the most recent refresh anywhere on the screen.

### Health

A context whose pods are not coming up — anything not ready, failed, unknown, or with container
issues such as `CrashLoopBackOff` — is bordered **red** and listed as `down` in the status line. A
context still settling (pending or terminating pods) is bordered **amber**. The header keeps a tally
of healthy / settling / down contexts.

### Themes

Twelve themes ship with `kd`. The default is `plain` — a quiet monochrome look in the spirit of
`mc -b`, where only a failing context takes colour. The rest are `kubernetes` (built on the
Kubernetes brand blue `#326CE5`), `cyberpunk`, `matrix`, `dracula`, `nord`, `gruvbox`, `tokyo-night`,
`monokai`, `ember`, `deep-sea` and `paper` (light). Pick one from the header control or cycle with
`Ctrl+T`; the choice is remembered.

Every theme is contrast-tested: header, status line and pod-state colours must clear a 3:1 ratio
against their background, so no theme can ship with text you cannot read.

### Remembered state

Theme, refresh interval and the folded contexts of each namespace live in
`${XDG_CONFIG_HOME:-~/.config}/kd/state.json`, written atomically.

## Requirements

`kubectl` on `PATH`, already authenticated against the contexts you care about (for GKE that means a
working `gke-gcloud-auth-plugin`). Unreachable contexts are reported in the status line instead of
breaking the scan. `kd` asks each cluster once which resource kinds it serves, so a cluster without
Argo Rollouts costs no extra queries.

Python 3.11 or newer.

## Development

```bash
mise run check      # lint, formatting and tests
mise run test
mise run lint
mise run fmt
```

Tests drive the real UI through Textual's pilot — keystrokes go through the app's own event and
keymap pipeline and assertions read the painted output, so a widget that renders at zero size or a
worker that never delivers cannot pass.

## Licence

MIT — see [LICENSE](LICENSE).
