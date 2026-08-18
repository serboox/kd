from __future__ import annotations

from collections import Counter

from rich.markup import escape

from .kube import RESOURCE_KINDS, ContextReport, ImageGroup, PodStats, short_image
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


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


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


def pod_states(stats: PodStats, palette: Palette) -> str:
    parts = [
        f"[{getattr(palette, tone)}]{DOT} {getattr(stats, attr)} {label}[/]"
        for attr, label, tone in POD_BUCKETS
        if getattr(stats, attr)
    ]
    return f"  [{palette.muted}]·[/]  ".join(parts)


def image_labels(groups: tuple[ImageGroup, ...]) -> dict[str, str]:
    """Short names, except where two registries would end up looking like one image."""
    short = {image: short_image(image) for group in groups for image in group.images}
    clashing = {name for name, count in Counter(short.values()).items() if count > 1}
    return {image: image if name in clashing else name for image, name in short.items()}


def image_lines(groups: tuple[ImageGroup, ...], palette: Palette) -> list[str]:
    """One line per distinct image set, so a half-rolled-out version cannot hide."""
    if not groups:
        return []
    labels = image_labels(groups)

    def names_of(group: ImageGroup) -> str:
        return "  ".join(f"[{palette.accent}]{escape(labels[image])}[/]" for image in group.images)

    if len(groups) == 1:
        return [f"[{palette.muted}]image[/]  {names_of(groups[0])}"]

    lines = [f"[{palette.muted}]images[/] [{palette.warning}]{len(groups)} versions live[/]"]
    for group in groups:
        lines.append(
            f"  {names_of(group)}  [{palette.muted}]·[/]  "
            f"[{palette.text}]{plural(group.stats.total, 'pod')}[/]  "
            f"{pod_states(group.stats, palette)}"
        )
    return lines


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
    images = image_lines(report.images, palette)
    if images:
        lines.append("")
        lines.extend(images)
    lines.append("")
    lines.extend(count_lines(report, palette))
    if report.unavailable:
        readable = ", ".join(escape(label) for label in report.unavailable)
        lines.append(f"[{palette.muted}]not available here: {readable}[/]")
    return "\n".join(lines)


def ago(seconds: float | None) -> str:
    """Coarse on purpose: a per-second age would repaint the screen once a second for nothing."""
    if seconds is None:
        return "never"
    if seconds < 10:
        return "just now"
    if seconds < 60:
        return f"{int(seconds // 10) * 10}s ago"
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
    line = pod_line(report.pods, palette)
    if len(report.images) == 1:
        labels = image_labels(report.images)
        names = " ".join(escape(labels[image]) for image in report.images[0].images)
        line += f"  [{palette.muted}]·[/]  [{palette.accent}]{names}[/]"
    elif len(report.images) > 1:
        line += f"  [{palette.muted}]·[/]  [{palette.warning}]{len(report.images)} versions live[/]"
    return line


def duration(seconds: float | None) -> str:
    """kubectl-style compact age: 5d, 3h, 12m, 45s."""
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"
