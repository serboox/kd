from __future__ import annotations

import threading
import time
from collections import Counter, deque
from dataclasses import dataclass

from rich.markup import escape
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    OptionList,
    RichLog,
    Select,
    Static,
)
from textual.widgets.option_list import Option

from .kube import (
    AuthExpired,
    ContextReport,
    Inventory,
    KubectlClient,
    KubectlError,
    PodDetail,
    short_context,
    short_image,
)
from .render import (
    ago,
    duration,
    health,
    health_colour,
    plural,
    report_markup,
    summary_line,
)
from .state import UiState
from .theme import DEFAULT_SKIN, SKINS, THEME_NAMES, Palette, palette_of

REFRESH_INTERVALS: tuple[int, ...] = (0, 5, 10, 30, 60, 300)
DEFAULT_INTERVAL = 30
INTERVAL_LABELS: dict[int, str] = {0: "off", 5: "5s", 10: "10s", 30: "30s", 60: "1m", 300: "5m"}

MAX_CONTEXT_FAILURES = 3

# Age labels move in ten-second steps, so a two-second tick is already finer than the text.
FINE_CLOCK = 2.0
COARSE_CLOCK = 15.0

HELM = "⎈"
SEPARATOR = "│"

LIST_NAVIGATION = {
    "up": "cursor_up",
    "down": "cursor_down",
    "pageup": "page_up",
    "pagedown": "page_down",
    "home": "first",
    "end": "last",
}


def joined(segments: list[str], palette: Palette) -> str:
    return f"  [{palette.muted}]{SEPARATOR}[/]  ".join(segments)


@dataclass
class Scan:
    contexts: tuple[str, ...] = ()
    inventory: Inventory | None = None
    error: str | None = None


def known_interval(seconds: int) -> int:
    return seconds if seconds in REFRESH_INTERVALS else DEFAULT_INTERVAL


def known_theme(name: str) -> str:
    return name if name in SKINS else DEFAULT_SKIN


class ThemePicker(Horizontal):
    """The theme control, identical wherever it appears."""

    def __init__(self, current: str) -> None:
        super().__init__(id="theme-bar")
        self.current = current

    def compose(self) -> ComposeResult:
        yield Label(f"{HELM} theme", id="theme-label")
        yield Select(
            [(name, name) for name in THEME_NAMES],
            value=self.current,
            allow_blank=False,
            compact=True,
            id="theme",
        )


class NamespaceScreen(Screen):
    BINDINGS = [
        ("escape", "app.quit", "Quit"),
        ("ctrl+r", "rescan", "Rescan"),
    ]

    scan_error: str | None = None

    def compose(self) -> ComposeResult:
        app: KdApp = self.app  # type: ignore[assignment]
        yield Header()
        yield Horizontal(
            Static(f"{HELM} [bold]kd[/bold]  namespaces across every context", id="brand"),
            ThemePicker(known_theme(app.state.theme)),
            id="brand-bar",
        )
        yield Input(placeholder="filter namespaces…", id="filter")
        yield OptionList(id="namespaces")
        yield Static("scanning contexts…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#filter", Input).focus()
        self.scan()

    def action_rescan(self) -> None:
        self.query_one("#status", Static).update("scanning contexts…")
        self.scan()

    @work(thread=True, exclusive=True)
    def scan(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        if app.stopping:
            return
        try:
            contexts = app.contexts or app.client.contexts()
            result = Scan(contexts=tuple(contexts), inventory=app.client.inventory(contexts))
        except AuthExpired as exc:
            self.app.call_from_thread(app.stop_for_error, str(exc))
            return
        except (KubectlError, OSError) as exc:
            result = Scan(error=str(exc))
        self.app.call_from_thread(self.apply, result)

    def apply(self, scan: Scan) -> None:
        if not self.is_attached:
            return
        app: KdApp = self.app  # type: ignore[assignment]
        palette = app.palette
        status = self.query_one("#status", Static)
        self.scan_error = scan.error or (None if scan.inventory else "no data")
        if self.scan_error is not None:
            status.update(f"[{palette.dead}]▲ {escape(self.scan_error)}[/]")
            return

        app.inventory = scan.inventory
        app.scanned_contexts = scan.contexts
        app.state.known_contexts(scan.contexts)
        self.refresh_options()
        self.repaint()

        if app.startup_namespace:
            namespace = app.startup_namespace
            app.startup_namespace = None
            self.open_namespace(namespace)

    def repaint(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        palette = app.palette
        if self.scan_error is not None:
            self.query_one("#status", Static).update(
                f"[{palette.dead}]▲ {escape(self.scan_error)}[/]"
            )
            return
        if app.inventory is None:
            return
        segments = [
            f"[bold {palette.text}]{len(app.inventory.namespaces)}[/] "
            f"[{palette.muted}]namespaces[/]",
            f"[bold {palette.text}]{len(app.scanned_contexts)}[/] "
            f"[{palette.muted}]contexts scanned[/]",
        ]
        for context, reason in app.inventory.errors.items():
            segments.append(
                f"[{palette.dead}]▲ {escape(short_context(context))}[/] "
                f"[{palette.muted}]{escape(reason)}[/]"
            )
        self.query_one("#status", Static).update(joined(segments, palette))
        self.refresh_options()

    def refresh_options(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        palette = app.palette
        needle = self.query_one("#filter", Input).value.strip().lower()
        options = self.query_one("#namespaces", OptionList)
        highlighted = options.highlighted
        options.clear_options()
        if app.inventory is None:
            return
        for entry in app.inventory.namespaces:
            if needle and needle not in entry.name.lower():
                continue
            name = escape(f"{entry.name:<42}")
            count = plural(len(entry.contexts), "context")
            options.add_option(
                Option(f"{name}[{palette.muted}]{HELM} {count}[/]", id=entry.name),
            )
        if options.option_count:
            options.highlighted = min(highlighted or 0, options.option_count - 1)

    def on_key(self, event: events.Key) -> None:
        """Arrow keys walk the list while the filter keeps the focus and the typing."""
        action = LIST_NAVIGATION.get(event.key)
        if action is None or not self.query_one("#filter", Input).has_focus:
            return
        event.prevent_default()
        event.stop()
        options = self.query_one("#namespaces", OptionList)
        if options.option_count:
            getattr(options, f"action_{action}")()

    @on(Input.Changed, "#filter")
    def on_filter_changed(self) -> None:
        self.refresh_options()

    @on(Input.Submitted, "#filter")
    def on_filter_submitted(self) -> None:
        options = self.query_one("#namespaces", OptionList)
        if options.option_count:
            index = options.highlighted or 0
            selected = options.get_option_at_index(index)
            if selected.id:
                self.open_namespace(selected.id)

    @on(OptionList.OptionSelected, "#namespaces")
    def on_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id:
            self.open_namespace(event.option.id)

    def open_namespace(self, namespace: str) -> None:
        self.app.push_screen(ReportScreen(namespace))


class ContextBlock(Static):
    """One context's slice of the namespace: focusable, collapsible, self-timing."""

    can_focus = True

    BINDINGS = [
        ("up", "screen.move(-1)", "Prev"),
        ("down", "screen.move(1)", "Next"),
        ("shift+up", "screen.reorder(-1)", "Move up"),
        ("shift+down", "screen.reorder(1)", "Move down"),
        ("left", "app.pop_screen", "Back"),
        ("right", "screen.open_pods", "Pods"),
    ]

    def __init__(self, context: str, collapsed: bool, palette: Palette) -> None:
        super().__init__("", classes="block")
        self.context = context
        self.report: ContextReport | None = None
        self.collapsed = collapsed
        self.palette = palette
        self.refreshing = True
        self.paused = False

    def on_mount(self) -> None:
        self.redraw()

    def set_report(self, report: ContextReport, paused: bool = False) -> None:
        self.report = report
        self.refreshing = False
        self.paused = paused
        self.redraw()

    def mark_refreshing(self) -> None:
        self.refreshing = True
        self.redraw()

    def toggle(self) -> None:
        self.collapsed = not self.collapsed
        self.redraw()

    def restyle(self, palette: Palette) -> None:
        self.palette = palette
        self.redraw()

    def redraw(self) -> None:
        report = self.report
        state = health(report) if report is not None else "unknown"
        self.set_class(state == "down", "failing")
        self.set_class(state == "busy", "settling")
        self.set_class(self.collapsed, "collapsed")

        if report is None:
            self.update(f"[{self.palette.muted}]loading…[/]")
        elif self.collapsed:
            self.update(summary_line(report, self.palette))
        else:
            self.update(report_markup(report, self.palette))
        self.retitle(state)
        self.retime()

    def retitle(self, state: str) -> None:
        colour = health_colour(state, self.palette) if self.report else self.palette.muted
        fold = "▸" if self.collapsed else "▾"
        name = escape(short_context(self.context))
        self.border_title = f"[{colour}]●[/] [bold]{name}[/bold] [{self.palette.muted}]{fold}[/]"

    def retime(self) -> None:
        """Keep the age of the data visible; a refresh in flight is a note, not a replacement."""
        age = "loading…" if self.report is None else ago(self.age)
        marker = (
            " ⏸ gave up, press r to retry" if self.paused else (" ↻" if self.refreshing else "")
        )
        subtitle = escape(f"{self.context}  ·  {age}{marker}")
        if subtitle != self.border_subtitle:
            self.border_subtitle = subtitle

    @property
    def age(self) -> float | None:
        if self.report is None:
            return None
        return time.monotonic() - self.report.updated_at


class ReportScreen(Screen):
    BINDINGS = [
        ("escape,left", "app.pop_screen", "Namespaces"),
        ("up", "move(-1)", "Prev"),
        ("down", "move(1)", "Next"),
        ("shift+up", "reorder(-1)", "Move up"),
        ("shift+down", "reorder(1)", "Move down"),
        ("space", "toggle", "Fold"),
        ("enter,right", "open_pods", "Pods"),
        ("r", "reload_one", "Refresh one"),
        ("R", "reload_all", "Refresh all"),
        ("i", "cycle_interval", "Interval"),
        ("t", "app.cycle_theme", "Theme"),
        ("q", "app.quit", "Quit"),
    ]

    def __init__(self, namespace: str) -> None:
        super().__init__()
        self.namespace = namespace
        self.contexts: tuple[str, ...] = ()
        self.empty_notice: Static | None = None
        self.last_refresh: float | None = None
        self.interval_index = 0
        self.auto_timer = None
        self.clock_timer = None
        self.generation: dict[str, int] = {}
        self.inflight: set[str] = set()
        self.failures: Counter[str] = Counter()
        self.paused: set[str] = set()
        self.clock_period = FINE_CLOCK
        self.status_text = ""

    def compose(self) -> ComposeResult:
        app: KdApp = self.app  # type: ignore[assignment]
        yield Header()
        yield Horizontal(
            Static(f"{HELM} [bold]{escape(self.namespace)}[/bold]", id="summary"),
            Static("", id="health"),
            Label("auto-refresh every", id="interval-label"),
            Select(
                [(INTERVAL_LABELS[seconds], seconds) for seconds in REFRESH_INTERVALS],
                value=known_interval(app.state.refresh_interval),
                allow_blank=False,
                compact=True,
                id="interval",
            ),
            ThemePicker(known_theme(app.state.theme)),
            id="summary-bar",
        )
        yield VerticalScroll(id="blocks")
        yield Static("loading…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        self.interval_index = self.index_of(known_interval(app.state.refresh_interval))
        found = app.inventory.contexts_with(self.namespace) if app.inventory else ()
        self.contexts = app.state.ordered(found)
        blocks = self.query_one("#blocks", VerticalScroll)
        if not self.contexts:
            self.empty_notice = Static(classes="empty")
            blocks.mount(self.empty_notice)
            self.paint_empty_notice()
        for context in self.contexts:
            blocks.mount(
                ContextBlock(
                    context,
                    collapsed=app.state.is_collapsed(self.namespace, context),
                    palette=app.palette,
                )
            )
        self.clock_timer = self.set_interval(FINE_CLOCK, self.retime)
        self.apply_interval()
        for block in self.blocks:
            self.refresh_block(block)
        self.update_status()
        if self.contexts:
            self.call_after_refresh(self.focus_block, 0)

    def on_unmount(self) -> None:
        """Leave nothing behind: a popped screen must not keep polling clusters."""
        for timer in (self.auto_timer, self.clock_timer):
            if timer is not None:
                timer.stop()
        self.auto_timer = None
        self.clock_timer = None
        self.workers.cancel_group(self, "context")

    @staticmethod
    def index_of(seconds: int) -> int:
        return REFRESH_INTERVALS.index(seconds) if seconds in REFRESH_INTERVALS else 0

    @property
    def blocks(self) -> list[ContextBlock]:
        return list(self.query(ContextBlock))

    def paint_empty_notice(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        if self.empty_notice is not None:
            self.empty_notice.update(
                f"[{app.palette.muted}]this namespace exists in no reachable context[/]"
            )

    def repaint(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        for block in self.blocks:
            block.restyle(app.palette)
        self.paint_empty_notice()
        self.update_status()

    def focus_block(self, index: int) -> None:
        blocks = self.blocks
        if not blocks:
            return
        block = blocks[max(0, min(index, len(blocks) - 1))]
        block.focus()
        block.scroll_visible()

    def action_move(self, step: int) -> None:
        blocks = self.blocks
        if not blocks:
            return
        focused = next((i for i, block in enumerate(blocks) if block.has_focus), -1)
        self.focus_block((focused + step) % len(blocks) if focused >= 0 else 0)

    def action_reorder(self, step: int) -> None:
        """Move the selected context; the new order is global, unlike folding."""
        block = self.focused_block()
        blocks = self.blocks
        if block is None:
            return
        index = blocks.index(block)
        target = index + step
        if not 0 <= target < len(blocks):
            return

        neighbour = blocks[target]
        app: KdApp = self.app  # type: ignore[assignment]
        app.state.swap_contexts(block.context, neighbour.context)

        container = self.query_one("#blocks", VerticalScroll)
        if step < 0:
            container.move_child(block, before=neighbour)
        else:
            container.move_child(block, after=neighbour)
        self.contexts = tuple(item.context for item in self.blocks)
        block.focus()
        block.scroll_visible()
        self.update_status()

    def action_toggle(self) -> None:
        block = self.focused_block()
        if block is None:
            return
        block.toggle()
        app: KdApp = self.app  # type: ignore[assignment]
        app.state.set_collapsed(self.namespace, block.context, block.collapsed)
        if not block.collapsed:
            self.refresh_block(block)
        self.update_status()

    def action_open_pods(self) -> None:
        block = self.focused_block()
        if block is not None:
            self.app.push_screen(PodScreen(block.context, self.namespace))

    def focused_block(self) -> ContextBlock | None:
        return next((block for block in self.blocks if block.has_focus), None)

    def action_reload_one(self) -> None:
        """An explicit retry is the only thing that revives a context kd gave up on."""
        block = self.focused_block()
        if block is None:
            return
        self.paused.discard(block.context)
        self.failures.pop(block.context, None)
        self.refresh_block(block)

    def refresh_block(self, block: ContextBlock) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        if block.context in self.inflight or block.context in self.paused or app.stopping:
            return
        block.mark_refreshing()
        self.reload_context(block.context)

    def action_reload_all(self) -> None:
        self.reload_all()

    def reload_all(self) -> None:
        """Folded contexts are out of sight and stay untouched until unfolded."""
        for block in self.blocks:
            if not block.collapsed:
                self.refresh_block(block)

    def action_cycle_interval(self) -> None:
        following = REFRESH_INTERVALS[(self.interval_index + 1) % len(REFRESH_INTERVALS)]
        self.query_one("#interval", Select).value = following

    @on(Select.Changed, "#interval")
    def on_interval_changed(self, event: Select.Changed) -> None:
        self.use_interval(int(event.value))

    def use_interval(self, seconds: int) -> None:
        if seconds not in REFRESH_INTERVALS or seconds == self.interval:
            return
        app: KdApp = self.app  # type: ignore[assignment]
        self.interval_index = self.index_of(seconds)
        app.state.set_refresh_interval(seconds)
        self.apply_interval()
        self.update_status()

    @property
    def interval(self) -> int:
        return REFRESH_INTERVALS[self.interval_index]

    def apply_interval(self) -> None:
        if self.auto_timer is not None:
            self.auto_timer.stop()
            self.auto_timer = None
        if self.interval:
            self.auto_timer = self.set_interval(self.interval, self.reload_all)

    def reload_context(self, context: str) -> None:
        """A cluster slower than the refresh interval must not be restarted into starvation."""
        app: KdApp = self.app  # type: ignore[assignment]
        if context in self.inflight or context in self.paused or app.stopping:
            return
        generation = self.generation.get(context, 0) + 1
        self.generation[context] = generation
        self.inflight.add(context)
        self.fetch_context(context, generation)

    @work(thread=True, group="context", exit_on_error=False)
    def fetch_context(self, context: str, generation: int) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        try:
            report = app.client.report(context, self.namespace)
        except AuthExpired as exc:
            report = ContextReport(context=context, error=str(exc), hopeless=True)
        except Exception as exc:  # noqa: BLE001 - a broken context must not hang on "refreshing"
            report = ContextReport(context=context, error=str(exc) or exc.__class__.__name__)
        self.app.call_from_thread(self.deliver, report, generation)

    def deliver(self, report: ContextReport, generation: int) -> None:
        """Drop results of superseded requests so a slow reply cannot bury a fresh one."""
        self.inflight.discard(report.context)
        if not self.is_attached or generation != self.generation.get(report.context):
            return
        self.note_outcome(report)
        for block in self.blocks:
            if block.context == report.context:
                block.set_report(report, paused=report.context in self.paused)
        self.last_refresh = time.monotonic()
        self.update_status()

    def note_outcome(self, report: ContextReport) -> None:
        """Stop polling a context that keeps failing; spinning on it only burns CPU."""
        if not report.error:
            self.failures.pop(report.context, None)
            self.paused.discard(report.context)
            return

        self.failures[report.context] += 1
        hopeless = report.hopeless or self.failures[report.context] >= MAX_CONTEXT_FAILURES
        if not hopeless:
            return

        self.paused.add(report.context)
        app: KdApp = self.app  # type: ignore[assignment]
        unusable = self.paused | set(app.inventory.errors if app.inventory else ())
        if app.scanned_contexts and unusable.issuperset(app.scanned_contexts):
            app.stop_for_error(f"every context is failing — last error: {report.error}")

    def update_health(self, palette: Palette) -> None:
        tally = Counter(
            health(block.report) if block.report is not None else "loading" for block in self.blocks
        )
        chips = [
            f"[{health_colour(state, palette)}]●[/] [{palette.muted}]{tally[state]} {label}[/]"
            for state, label in (
                ("ok", "healthy"),
                ("busy", "settling"),
                ("down", "down"),
                ("loading", "loading"),
            )
            if tally[state]
        ]
        self.query_one("#health", Static).update("  ".join(chips))

    def retime(self) -> None:
        for block in self.blocks:
            block.retime()
        self.update_status()
        self.pace_clock()

    def pace_clock(self) -> None:
        """Tick every second only while a second still changes what is on screen."""
        wanted = COARSE_CLOCK if self.settled() else FINE_CLOCK
        if wanted == self.clock_period or self.clock_timer is None:
            return
        self.clock_timer.stop()
        self.clock_period = wanted
        self.clock_timer = self.set_interval(wanted, self.retime)

    def settled(self) -> bool:
        """Nothing on screen will change within a second: no request out, every age coarse."""
        if self.inflight:
            return False
        return all(block.age is not None and block.age >= 60 for block in self.blocks)

    def update_status(self) -> None:
        if not self.is_attached:
            return
        app: KdApp = self.app  # type: ignore[assignment]
        palette = app.palette
        reports = [block.report for block in self.blocks if block.report is not None]
        healthy = [report for report in reports if not report.error]
        broken = {report.context for report in reports if report.error}
        unreachable = set(app.inventory.errors if app.inventory else ()) | broken
        absent = [
            escape(short_context(ctx))
            for ctx in app.scanned_contexts
            if ctx not in self.contexts and ctx not in unreachable
        ]
        folded = sum(1 for block in self.blocks if block.collapsed)
        age = ago(None if self.last_refresh is None else time.monotonic() - self.last_refresh)
        self.update_health(palette)

        segments = [
            f"[bold {palette.text}]{plural(len(healthy), 'context')}[/] "
            f"[{palette.muted}]with[/] [bold {palette.text}]{escape(self.namespace)}[/]",
            f"[{palette.muted}]auto-refresh[/] [{palette.accent}]"
            f"{INTERVAL_LABELS[self.interval]}[/]",
            f"[{palette.muted}]updated[/] [{palette.text}]{age}[/]",
        ]
        if folded:
            segments.append(f"[{palette.muted}]▸ {folded} folded (not refreshed)[/]")
        if broken:
            names = ", ".join(escape(short_context(ctx)) for ctx in sorted(broken))
            segments.append(f"[{palette.dead}]▲ down: {names}[/]")
        if unreachable - broken:
            names = ", ".join(escape(short_context(ctx)) for ctx in sorted(unreachable - broken))
            segments.append(f"[{palette.dead}]▲ unreachable: {names}[/]")
        if absent:
            segments.append(f"[{palette.muted}]absent in: {', '.join(absent)}[/]")

        status = joined(segments, palette)
        if status != self.status_text:
            self.status_text = status
            self.query_one("#status", Static).update(status)


POD_COLUMNS = ("pod", "ready", "status", "restarts", "age", "cpu", "memory", "image", "node")


class PodScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("left", "app.pop_screen", "Back", priority=True),
        Binding("enter,right", "open_logs", "Logs", priority=True),
        Binding("r", "reload", "Refresh"),
        Binding("q", "app.quit", "Quit"),
    ]

    def action_open_logs(self) -> None:
        table = self.query_one("#pods", DataTable)
        if not self.pods or table.cursor_row is None:
            return
        index = min(table.cursor_row, len(self.pods) - 1)
        self.app.push_screen(LogScreen(self.context, self.namespace, self.pods[index]))

    def __init__(self, context: str, namespace: str) -> None:
        super().__init__()
        self.context = context
        self.namespace = namespace
        self.generation = 0
        self.pods: tuple[PodDetail, ...] = ()

    def compose(self) -> ComposeResult:
        yield Header()
        yield Horizontal(
            Static(
                f"{HELM} [bold]{escape(self.namespace)}[/bold] "
                f"[dim]on[/dim] [bold]{escape(short_context(self.context))}[/bold]",
                id="summary",
            ),
            id="summary-bar",
        )
        yield DataTable(id="pods", zebra_stripes=True, cursor_type="row")
        yield Static("loading…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#pods", DataTable)
        for column in POD_COLUMNS:
            table.add_column(column, key=column)
        self.load()

    def action_reload(self) -> None:
        self.load()

    def load(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        if app.stopping:
            return
        self.generation += 1
        self.fetch(self.generation)

    @work(thread=True, exclusive=True)
    def fetch(self, generation: int) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        try:
            pods = app.client.pods(self.context, self.namespace)
        except Exception as exc:  # noqa: BLE001 - the screen must show why, not stay blank
            self.app.call_from_thread(self.fail, str(exc) or exc.__class__.__name__, generation)
            return
        self.app.call_from_thread(self.show, pods, generation)

    def fail(self, message: str, generation: int) -> None:
        if self.is_attached and generation == self.generation:
            palette = self.app.palette  # type: ignore[attr-defined]
            self.query_one("#status", Static).update(f"[{palette.dead}]▲ {escape(message)}[/]")

    def show(self, pods: tuple[PodDetail, ...], generation: int) -> None:
        """Drop a superseded reload so a slow reply cannot bury a fresh pod list."""
        if not self.is_attached or generation != self.generation:
            return
        self.pods = pods
        palette: Palette = self.app.palette  # type: ignore[attr-defined]
        table = self.query_one("#pods", DataTable)
        table.clear()
        for pod in pods:
            colour = palette.text if pod.healthy else palette.dead
            restarts = str(pod.restarts)
            if pod.last_issue:
                restarts += f" ({pod.last_issue})"
            table.add_row(
                Text(pod.name, style=colour),
                Text(pod.ready, style=colour),
                Text(pod.status, style=palette.alive if pod.healthy else palette.dead),
                Text(restarts, style=palette.warning if pod.restarts else palette.muted),
                Text(duration(pod.age_seconds), style=palette.text),
                Text(pod.cpu or "-", style=palette.text if pod.cpu else palette.muted),
                Text(pod.memory or "-", style=palette.text if pod.memory else palette.muted),
                Text("  ".join(short_image(image) for image in pod.images), style=palette.accent),
                Text(pod.node or "-", style=palette.muted),
            )

        unhealthy = sum(1 for pod in pods if not pod.healthy)
        restarted = sum(pod.restarts for pod in pods)
        measured = sum(1 for pod in pods if pod.cpu)
        segments = [
            f"[bold {palette.text}]{plural(len(pods), 'pod')}[/]",
            f"[{palette.muted}]full context[/] [{palette.text}]{escape(self.context)}[/]",
        ]
        if unhealthy:
            segments.insert(1, f"[{palette.dead}]▲ {unhealthy} unhealthy[/]")
        if restarted:
            segments.insert(1, f"[{palette.warning}]↻ {restarted} restarts[/]")
        if pods and not measured:
            segments.append(f"[{palette.muted}]no metrics-server[/]")
        elif pods and measured < len(pods):
            segments.append(f"[{palette.muted}]metrics for {measured} of {len(pods)} pods[/]")
        self.query_one("#status", Static).update(joined(segments, palette))


LOG_BUFFER = 5000
LOG_FLUSH = 0.2


class LogScreen(Screen):
    """One pod's log: a snapshot by default, a live stream on demand."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("left", "app.pop_screen", "Back", priority=True),
        Binding("f", "toggle_follow", "Follow"),
        Binding("r", "reload", "Reload"),
        Binding("p", "toggle_previous", "Previous run"),
        Binding("c", "next_container", "Container"),
        Binding("w", "toggle_wrap", "Wrap"),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self, context: str, namespace: str, pod: PodDetail) -> None:
        super().__init__()
        self.context = context
        self.namespace = namespace
        self.pod = pod
        self.container_index = 0
        self.following = False
        self.previous = False
        self.generation = 0
        self.pending: deque[str] = deque(maxlen=LOG_BUFFER)
        self.flush_timer = None
        self.stream_handle = None
        self.stream_lock = threading.Lock()

    @property
    def container(self) -> str | None:
        if len(self.pod.containers) <= 1:
            return self.pod.containers[0] if self.pod.containers else None
        return self.pod.containers[self.container_index % len(self.pod.containers)]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Horizontal(
            Static(f"{HELM} [bold]{escape(self.pod.name)}[/bold]", id="summary"),
            Static("", id="logmode"),
            id="summary-bar",
        )
        yield RichLog(id="log", max_lines=LOG_BUFFER, wrap=False, highlight=False, markup=False)
        yield Static("loading…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.flush_timer = self.set_interval(LOG_FLUSH, self.flush, pause=True)
        self.reload()

    def on_unmount(self) -> None:
        """A follow left running would keep a kubectl and its auth helper alive for nothing."""
        self.generation += 1
        self.following = False
        self.stop_stream()
        if self.flush_timer is not None:
            self.flush_timer.stop()
            self.flush_timer = None
        self.workers.cancel_node(self)

    def stop_stream(self) -> None:
        with self.stream_lock:
            stream, self.stream_handle = self.stream_handle, None
        if stream is not None:
            stream.stop()

    def action_reload(self) -> None:
        self.reload()

    def action_toggle_follow(self) -> None:
        self.following = not self.following
        self.reload()

    def action_toggle_previous(self) -> None:
        self.previous = not self.previous
        self.following = False
        self.reload()

    def action_next_container(self) -> None:
        if len(self.pod.containers) > 1:
            self.container_index += 1
            self.reload()

    def action_toggle_wrap(self) -> None:
        log = self.query_one("#log", RichLog)
        log.wrap = not log.wrap
        log.refresh()

    def reload(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        if app.stopping:
            return
        self.generation += 1
        self.stop_stream()
        self.workers.cancel_group(self, "log")
        self.query_one("#log", RichLog).clear()
        with self.stream_lock:
            self.pending.clear()
        self.describe()
        if self.following:
            self.flush_timer.resume()
            self.stream(self.generation)
        else:
            self.flush_timer.pause()
            self.snapshot(self.generation)

    @work(thread=True, group="log", exit_on_error=False)
    def snapshot(self, generation: int) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        try:
            text = app.client.logs(
                self.context,
                self.namespace,
                self.pod.name,
                container=self.container,
                previous=self.previous,
            )
        except Exception as exc:  # noqa: BLE001 - the screen must say why, not stay blank
            self.app.call_from_thread(self.fail, str(exc) or exc.__class__.__name__, generation)
            return
        self.app.call_from_thread(self.show, text.splitlines(), generation)

    @work(thread=True, group="log", exit_on_error=False)
    def stream(self, generation: int) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        try:
            handle = app.client.follow_logs(
                self.context,
                self.namespace,
                self.pod.name,
                container=self.container,
            )
        except Exception as exc:  # noqa: BLE001 - a stream that will not start must say so
            self.app.call_from_thread(self.fail, str(exc) or exc.__class__.__name__, generation)
            return

        with self.stream_lock:
            # Claim the handle under the same lock that retires it, or a reload racing with
            # this line would leave the newer kubectl running with nobody holding it.
            if generation != self.generation:
                handle.stop()
                return
            self.stream_handle = handle

        try:
            for line in handle.lines():
                if generation != self.generation:
                    return
                with self.stream_lock:
                    self.pending.append(line.rstrip("\n"))
        except Exception as exc:  # noqa: BLE001 - a stream that dies must say so
            self.app.call_from_thread(self.fail, str(exc) or exc.__class__.__name__, generation)
            return
        self.app.call_from_thread(self.stream_ended, generation)

    def stream_ended(self, generation: int) -> None:
        """A pod that stopped writing ends the stream; saying "following" then would be a lie."""
        if not self.is_attached or generation != self.generation:
            return
        self.flush()
        self.following = False
        self.stop_stream()
        if self.flush_timer is not None:
            self.flush_timer.pause()
        self.describe()

    def flush(self) -> None:
        """Batch the stream: a repaint per line would spin the CPU on a chatty pod."""
        if not self.is_attached:
            return
        with self.stream_lock:
            lines = list(self.pending)
            self.pending.clear()
        if not lines:
            return
        log = self.query_one("#log", RichLog)
        for line in lines:
            log.write(line)
        self.describe(len(lines))

    def show(self, lines: list[str], generation: int) -> None:
        if not self.is_attached or generation != self.generation:
            return
        log = self.query_one("#log", RichLog)
        for line in lines:
            log.write(line)
        self.describe(len(lines))

    def fail(self, message: str, generation: int) -> None:
        if not self.is_attached or generation != self.generation:
            return
        palette: Palette = self.app.palette  # type: ignore[attr-defined]
        self.following = False
        self.stop_stream()
        if self.flush_timer is not None:
            self.flush_timer.pause()
        self.query_one("#logmode", Static).update(f"[{palette.muted}]stopped[/]")
        self.query_one("#status", Static).update(f"[{palette.dead}]▲ {escape(message)}[/]")

    def describe(self, added: int = 0) -> None:
        if not self.is_attached:
            return
        palette: Palette = self.app.palette  # type: ignore[attr-defined]
        mode = "following" if self.following else "snapshot"
        colour = palette.alive if self.following else palette.muted
        self.query_one("#logmode", Static).update(
            f"[{colour}]{mode}[/]"
            + (f"  [{palette.muted}]{self.previous and 'previous run' or ''}[/]")
        )
        segments = [
            f"[{palette.muted}]container[/] [{palette.text}]{escape(self.container or '-')}[/]",
            f"[{palette.muted}]on[/] [{palette.text}]{escape(short_context(self.context))}[/]",
            f"[{palette.muted}]f follow · p previous run · r reload · w wrap[/]",
        ]
        if added:
            segments.insert(1, f"[{palette.muted}]{plural(added, 'line')}[/]")
        self.query_one("#status", Static).update(joined(segments, palette))


class KdApp(App[None]):
    CSS_PATH = "styles.tcss"
    TITLE = "kd"
    SUB_TITLE = "one namespace, every context"
    BINDINGS = [("ctrl+t", "cycle_theme", "Theme")]

    def __init__(
        self,
        client: KubectlClient,
        namespace: str | None = None,
        contexts: list[str] | None = None,
        state: UiState | None = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.contexts = contexts
        self.startup_namespace = namespace
        self.inventory: Inventory | None = None
        self.scanned_contexts: tuple[str, ...] = ()
        self.stopping = False
        self.stop_message: str | None = None
        self.state = state or UiState(
            default_interval=DEFAULT_INTERVAL,
            default_theme=DEFAULT_SKIN,
            known_intervals=REFRESH_INTERVALS,
            known_themes=SKINS,
        )

    @property
    def palette(self) -> Palette:
        return palette_of(self.theme)

    def on_mount(self) -> None:
        for skin in SKINS.values():
            self.register_theme(skin.theme)
        self.theme = known_theme(self.state.theme)
        self.push_screen(NamespaceScreen())

    def stop_for_error(self, message: str) -> None:
        """Fail fast and say why. kd never spins in the hope that something recovers."""
        if self.stopping:
            return
        self.stopping = True
        self.stop_message = message
        for screen in self.screen_stack:
            for timer in (
                getattr(screen, "auto_timer", None),
                getattr(screen, "clock_timer", None),
            ):
                if timer is not None:
                    timer.stop()
            self.workers.cancel_node(screen)
        terminate = getattr(self.client, "terminate_all", None)
        if terminate is not None:
            terminate()
        self.exit(return_code=1, message=f"kd: {message}")

    def action_cycle_theme(self) -> None:
        following = THEME_NAMES[(THEME_NAMES.index(self.theme) + 1) % len(THEME_NAMES)]
        self.use_theme(following)

    @on(Select.Changed, "#theme")
    def on_theme_changed(self, event: Select.Changed) -> None:
        self.use_theme(str(event.value))

    def use_theme(self, name: str) -> None:
        if name not in SKINS or name == self.theme:
            return
        self.theme = name
        self.state.set_theme(name)
        for screen in self.screen_stack:
            for picker in screen.query("#theme"):
                picker.value = name
            repaint = getattr(screen, "repaint", None)
            if repaint is not None:
                repaint()
