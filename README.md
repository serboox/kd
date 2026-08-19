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
│ images 2 versions live                                                                       │
│   app:1.42.0  ·  17 pods  ● 17 alive                                                         │
│   app:1.41.3  ·  5 pods  ● 5 alive                                                           │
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
│ image  app:1.42.0                                                                            │
│                                                                                              │
│ Deployments       2   Rollouts          0   StatefulSets      1   DaemonSets        0        │
╰──────────────────────────── gke_acme-prod_us-central1_dal-prod  ·  4s ago ───────────────────╯
╭─ ● ams-qa ▸ ─────────────────────────────────────────────────────────────────────────────────╮
│ pods  2  ·  ● 2 alive                                                                        │
╰──────────────────────────── gke_acme-qa_europe-west4_ams-qa  ·  2m ago ──────────────────────╯
 3 contexts with payments │ auto-refresh 30s │ updated 3s ago │ ▸ 1 folded (not refreshed)
```

## Install

With [mise](https://mise.jdx.dev) — `install` puts `kd` on your `PATH` (in `~/.local/bin`), so it
runs from anywhere:

```bash
mise run install      # install kd system-wide
mise run uninstall    # take it back off
```

To work on it instead of installing it:

```bash
mise run sync         # create the virtualenv
mise run run          # launch from the checkout
```

With uv directly:

```bash
uv tool install .     # same installation, without mise
uv sync && uv run kd  # or just run it from the checkout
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

**Report screen** — `↑` `↓` move the selection between context blocks (the selected one is filled,
not merely outlined); `Shift+↑` `Shift+↓` move the block itself; `→` or `Enter` opens its pod list;
`←` or `Esc` goes back to the namespaces; `Space` folds the focused block down to a single health
line; `r` refreshes just that context; `R` refreshes every unfolded one; `i` cycles the auto-refresh
interval; `q` quits.

**Pod list** — `↑` `↓` walk the pods; `→` or `Enter` opens the selected pod's log; `←` or `Esc`
returns to the report; `r` refreshes.

**Pod log** — `f` follows the log live, `p` shows the previous run (what a crash-looping pod said
before it died), `c` cycles containers when the pod has several, `w` toggles wrapping, `r` reloads,
`←` or `Esc` returns to the pod list.

Left and right read as depth throughout: `→` goes deeper, `←` comes back. On the namespace picker the
horizontal arrows stay with the filter text, where a cursor is what you actually want.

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

### Images

Each block shows the image versions its pods actually run, taken from the running containers rather
than the spec. When a namespace is mid-rollout, every distinct image set is listed on its own line
with its own pod tally, so a half-finished deployment or a forgotten old replicaset is visible at a
glance. Registry paths are trimmed and digests shortened, so `eu.pkg.dev/acme/repo/app:1.42.0` reads
as `app:1.42.0`. A folded block still says `2 versions live`.

### Pod detail

`Enter` on a context opens its pods: readiness, status, restart count with the reason the container
last died (`3 (OOMKilled (137))`), uptime, live CPU and memory, image version and node. Unhealthy
pods sort to the top. CPU and memory come from `kubectl top`; where no metrics API is installed the
columns read `-` and the status line says so.

```
 pod                     ready  status            restarts       age  cpu   memory  image        node
 api-7d9f-fghij          0/1    CrashLoopBackOff  3 (Error (2))  1m   -     -       app:1.42.0   node-b
 api-7d9f-abcde          1/1    Running           0              10d  9m    107Mi   app:1.42.0   node-a
 2 pods │ ↻ 3 restarts │ ▲ 1 unhealthy
```

### Logs

`Enter` on a pod opens its log: the last 500 lines by default, `f` for a live stream. Following spawns
one `kubectl logs --follow` and stops it the moment you leave the screen, switch container, or turn
following off — a stream left running would keep a kubectl and its auth helper alive for nothing.
Incoming lines are batched five times a second rather than repainting per line, and the buffer is
capped at 5000 lines, so a chatty pod costs neither CPU nor unbounded memory.

`p` reads `--previous`, which is usually the only way to see why a `CrashLoopBackOff` pod died.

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

Two things are remembered with deliberately different scopes:

- **The order of contexts is global.** Move a block with `Shift+↑` / `Shift+↓` in any namespace and
  every other namespace shows the contexts in that order. Contexts you have never moved keep their
  own alphabetical order behind the ones you have.
- **Folding belongs to its namespace.** Folding a context in one namespace says nothing about the
  same context in another — folding is about what you do not care about *here*.

Theme, refresh interval, the global context order and the folded contexts of each namespace live in
`${XDG_CONFIG_HOME:-~/.config}/kd/state.json`, written atomically.

## When things go wrong

`kd` never spins in the hope that something recovers — it says what happened and gets out of the way.

- **Expired cloud credentials.** A GKE context whose token has gone forks a `gcloud` auth helper on
  every single call; left alone that pins a core. `kd` recognises the failure, and if *every* context
  is logged out it quits with `cloud credentials expired — run \`gcloud auth login\`, then start kd
  again` and exit code 1. One cluster refusing credentials is not fatal: that block alone is parked.
- **A context that keeps failing** is retried three times, then parked with `⏸ gave up, press r to
  retry` in its border. Auto-refresh skips it, and `r` on it is the one thing that tries again.
- **Every context failing** ends the session with the last error rather than hammering all of them.
- **A context slower than the refresh interval** is never restarted while its request is in flight,
  so a far-away cluster is polled at the rate it can actually answer.

## Resource use

Measured on this project: ~0.1% of a core when idle, ~0.45% while the data on screen is fresh, and
below 1% while refreshing five contexts every five seconds. Age labels move in ten-second steps and
the clock coarsens once nothing on screen changes, so an unattended `kd` costs nothing to leave open.
Each cluster is asked once which resource kinds it serves and once whether it has a metrics API, and
no more than four kubectl calls run at a time — every GKE call forks a `gcloud` helper, and that is
the expensive part.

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
mise run sync       # refresh the virtualenv after a dependency change
```

Tests drive the real UI through Textual's pilot — keystrokes go through the app's own event and
keymap pipeline and assertions read the painted output, so a widget that renders at zero size or a
worker that never delivers cannot pass.

## Licence

MIT — see [LICENSE](LICENSE).
