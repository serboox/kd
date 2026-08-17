from __future__ import annotations

from rich.markup import escape

from .kube import RESOURCE_KINDS, ContextReport, PodStats
from .theme import ALIVE, DEAD, MUTED, PENDING, TERMINATING, TEXT, WARNING

POD_BUCKETS: tuple[tuple[str, str, str], ...] = (
    ("ready", "alive", ALIVE),
    ("not_ready", "not ready", WARNING),
    ("pending", "pending", PENDING),
    ("terminating", "terminating", TERMINATING),
    ("succeeded", "completed", MUTED),
    ("failed", "dead", DEAD),
    ("unknown", "unknown", DEAD),
)

COUNT_COLUMNS = 4
LABEL_WIDTH = 15


def pod_line(stats: PodStats) -> str:
    parts = [f"[bold {TEXT}]Pods[/bold {TEXT}] [bold {TEXT}]{stats.total}[/bold {TEXT}]"]
    for attr, label, color in POD_BUCKETS:
        value = getattr(stats, attr)
        if value:
            parts.append(f"[{color}]{value} {label}[/{color}]")
    if stats.restarts:
        parts.append(f"[{WARNING}]↻ {stats.restarts} restarts[/{WARNING}]")
    if stats.total == 0:
        parts.append(f"[{MUTED}]none[/{MUTED}]")
    return "  ".join(parts)


def issue_line(stats: PodStats) -> str | None:
    if not stats.issues:
        return None
    top = ", ".join(f"{reason} ×{count}" for reason, count in stats.issues.most_common(4))
    return f"[{DEAD}]! {escape(top)}[/{DEAD}]"


def count_lines(report: ContextReport, columns: int = COUNT_COLUMNS) -> list[str]:
    cells: list[str] = []
    for kind in RESOURCE_KINDS:
        if kind.kind not in report.counts:
            continue
        value = report.counts[kind.kind]
        style = TEXT if value else MUTED
        label = kind.label.ljust(LABEL_WIDTH)
        cells.append(f"[{style}]{label}[/{style}][bold {style}]{value:>4}[/bold {style}]")
    return ["   ".join(cells[i : i + columns]) for i in range(0, len(cells), columns)]


def report_markup(report: ContextReport) -> str:
    if report.error:
        return f"[{DEAD}]unreachable:[/{DEAD}] [{MUTED}]{escape(report.error)}[/{MUTED}]"

    lines = [pod_line(report.pods)]
    issues = issue_line(report.pods)
    if issues:
        lines.append(issues)
    lines.append("")
    lines.extend(count_lines(report))
    if report.unavailable:
        readable = ", ".join(escape(label) for label in report.unavailable)
        lines.append(f"[{MUTED}]not available here: {readable}[/{MUTED}]")
    return "\n".join(lines)


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    if seconds < 1:
        return "just now"
    if seconds < 60:
        return f"{int(seconds)}s ago"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    return f"{int(seconds // 3600)}h ago"


def health(report: ContextReport) -> str:
    """Traffic light for a context: something down, something settling, or all good."""
    if report.error:
        return "down"
    stats = report.pods
    if stats.failed or stats.unknown or stats.not_ready or stats.issues:
        return "down"
    if stats.pending or stats.terminating:
        return "busy"
    return "ok"


def summary_line(report: ContextReport) -> str:
    if report.error:
        return f"[{DEAD}]unreachable — {escape(report.error)}[/{DEAD}]"
    return pod_line(report.pods)
