from __future__ import annotations

from rich.markup import escape

from .kube import RESOURCE_KINDS, ContextReport, PodStats
from .theme import Palette

POD_BUCKETS: tuple[tuple[str, str, str], ...] = (
    ("ready", "alive", "alive"),
    ("not_ready", "not ready", "warning"),
    ("pending", "pending", "pending"),
    ("terminating", "terminating", "terminating"),
    ("succeeded", "completed", "muted"),
    ("failed", "dead", "dead"),
    ("unknown", "unknown", "dead"),
)

COUNT_COLUMNS = 4
LABEL_WIDTH = 15
DOT = "●"


def pod_line(stats: PodStats, palette: Palette) -> str:
    parts = [f"[{palette.muted}]pods[/]  [bold {palette.text}]{stats.total}[/]"]
    for attr, label, tone in POD_BUCKETS:
        value = getattr(stats, attr)
        if value:
            colour = getattr(palette, tone)
            parts.append(f"[{colour}]{DOT} {value} {label}[/]")
    if stats.restarts:
        parts.append(f"[{palette.warning}]↻ {stats.restarts} restarts[/]")
    if stats.total == 0:
        parts.append(f"[{palette.muted}]none[/]")
    return f"  [{palette.muted}]·[/]  ".join(parts)


def issue_line(stats: PodStats, palette: Palette) -> str | None:
    if not stats.issues:
        return None
    top = ", ".join(f"{reason} ×{count}" for reason, count in stats.issues.most_common(4))
    return f"[{palette.dead}]▲ {escape(top)}[/]"


def count_lines(report: ContextReport, palette: Palette, columns: int = COUNT_COLUMNS) -> list[str]:
    cells: list[str] = []
    for kind in RESOURCE_KINDS:
        if kind.kind not in report.counts:
            continue
        value = report.counts[kind.kind]
        label_colour = palette.text if value else palette.muted
        value_colour = palette.accent if value else palette.muted
        label = kind.label.ljust(LABEL_WIDTH)
        cells.append(f"[{label_colour}]{label}[/][bold {value_colour}]{value:>4}[/]")
    return ["   ".join(cells[i : i + columns]) for i in range(0, len(cells), columns)]


def report_markup(report: ContextReport, palette: Palette) -> str:
    if report.error:
        return f"[{palette.dead}]▲ unreachable[/]  [{palette.muted}]{escape(report.error)}[/]"

    lines = [pod_line(report.pods, palette)]
    issues = issue_line(report.pods, palette)
    if issues:
        lines.append(issues)
    lines.append("")
    lines.extend(count_lines(report, palette))
    if report.unavailable:
        readable = ", ".join(escape(label) for label in report.unavailable)
        lines.append(f"[{palette.muted}]not available here: {readable}[/]")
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


def health_colour(state: str, palette: Palette) -> str:
    return {
        "down": palette.dead,
        "busy": palette.warning,
        "loading": palette.muted,
    }.get(state, palette.alive)


def summary_line(report: ContextReport, palette: Palette) -> str:
    if report.error:
        return f"[{palette.dead}]▲ unreachable — {escape(report.error)}[/]"
    return pod_line(report.pods, palette)
