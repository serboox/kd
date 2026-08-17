from __future__ import annotations

from rich.markup import escape

from .kube import RESOURCE_KINDS, ContextReport, PodStats

POD_BUCKETS: tuple[tuple[str, str, str], ...] = (
    ("ready", "alive", "green"),
    ("not_ready", "not ready", "yellow"),
    ("pending", "pending", "cyan"),
    ("terminating", "terminating", "magenta"),
    ("succeeded", "completed", "blue"),
    ("failed", "dead", "red"),
    ("unknown", "unknown", "red"),
)

COUNT_COLUMNS = 4
LABEL_WIDTH = 15


def pod_line(stats: PodStats) -> str:
    parts = [f"[bold]Pods[/bold] [bold white]{stats.total}[/bold white]"]
    for attr, label, color in POD_BUCKETS:
        value = getattr(stats, attr)
        if value:
            parts.append(f"[{color}]{value} {label}[/{color}]")
    if stats.restarts:
        parts.append(f"[yellow]↻ {stats.restarts} restarts[/yellow]")
    if stats.total == 0:
        parts.append("[dim]none[/dim]")
    return "  ".join(parts)


def issue_line(stats: PodStats) -> str | None:
    if not stats.issues:
        return None
    top = ", ".join(f"{reason} ×{count}" for reason, count in stats.issues.most_common(4))
    return f"[red]! {escape(top)}[/red]"


def count_lines(report: ContextReport, columns: int = COUNT_COLUMNS) -> list[str]:
    cells: list[str] = []
    for kind in RESOURCE_KINDS:
        if kind.kind not in report.counts:
            continue
        value = report.counts[kind.kind]
        style = "white" if value else "dim"
        label = kind.label.ljust(LABEL_WIDTH)
        cells.append(f"[{style}]{label}[/{style}][bold {style}]{value:>4}[/bold {style}]")
    return ["   ".join(cells[i : i + columns]) for i in range(0, len(cells), columns)]


def report_markup(report: ContextReport) -> str:
    if report.error:
        return f"[red]unreachable:[/red] [dim]{escape(report.error)}[/dim]"

    lines = [pod_line(report.pods)]
    issues = issue_line(report.pods)
    if issues:
        lines.append(issues)
    lines.append("")
    lines.extend(count_lines(report))
    if report.unavailable:
        readable = ", ".join(escape(label) for label in report.unavailable)
        lines.append(f"[dim]not available here: {readable}[/dim]")
    return "\n".join(lines)
