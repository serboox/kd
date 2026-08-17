from __future__ import annotations

import time
from dataclasses import dataclass

from rich.markup import escape
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, OptionList, Static
from textual.widgets.option_list import Option

from .kube import ContextReport, Inventory, KubectlClient, KubectlError, short_context
from .render import ago, health, report_markup, summary_line
from .state import CollapseState
from .theme import DEAD, KUBERNETES_THEME, MUTED

REFRESH_INTERVALS: tuple[int, ...] = (0, 5, 10, 30, 60, 300)
DEFAULT_INTERVAL = 30

LIST_NAVIGATION = {
    "up": "cursor_up",
    "down": "cursor_down",
    "pageup": "page_up",
    "pagedown": "page_down",
    "home": "first",
    "end": "last",
}


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


@dataclass
class Scan:
    contexts: tuple[str, ...] = ()
    inventory: Inventory | None = None
    error: str | None = None


class NamespaceScreen(Screen):
    BINDINGS = [
        ("escape", "app.quit", "Quit"),
        ("r", "rescan", "Rescan"),
    ]

    def compose(self) -> ComposeResult:
        yield Header()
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
        try:
            contexts = app.contexts or app.client.contexts()
            result = Scan(contexts=tuple(contexts), inventory=app.client.inventory(contexts))
        except (KubectlError, OSError) as exc:
            result = Scan(error=str(exc))
        self.app.call_from_thread(self.apply, result)

    def apply(self, scan: Scan) -> None:
        if not self.is_attached:
            return
        status = self.query_one("#status", Static)
        if scan.error or scan.inventory is None:
            status.update(f"[red]{escape(scan.error or 'no data')}[/red]")
            return

        app: KdApp = self.app  # type: ignore[assignment]
        app.inventory = scan.inventory
        app.scanned_contexts = scan.contexts
        self.refresh_options()

        unreachable = ", ".join(
            f"{escape(short_context(ctx))} ({escape(reason)})"
            for ctx, reason in scan.inventory.errors.items()
        )
        total = len(scan.inventory.namespaces)
        message = f"{total} namespaces across all reachable contexts"
        if unreachable:
            message += f"  ·  [red]unreachable: {unreachable}[/red]"
        status.update(message)

        if app.startup_namespace:
            namespace = app.startup_namespace
            app.startup_namespace = None
            self.open_namespace(namespace)

    def refresh_options(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        needle = self.query_one("#filter", Input).value.strip().lower()
        options = self.query_one("#namespaces", OptionList)
        options.clear_options()
        if app.inventory is None:
            return
        for entry in app.inventory.namespaces:
            if needle and needle not in entry.name.lower():
                continue
            label = (
                f"{escape(f'{entry.name:<40}')} [dim]{plural(len(entry.contexts), 'context')}[/dim]"
            )
            options.add_option(Option(label, id=entry.name))
        if options.option_count:
            options.highlighted = 0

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

    def __init__(self, context: str, collapsed: bool) -> None:
        super().__init__("", classes="block")
        self.context = context
        self.report: ContextReport | None = None
        self.collapsed = collapsed
        self.border_title = escape(short_context(context))
        self.refreshing = True

    def on_mount(self) -> None:
        self.redraw()

    def set_report(self, report: ContextReport) -> None:
        self.report = report
        self.refreshing = False
        self.redraw()

    def mark_refreshing(self) -> None:
        self.refreshing = True
        self.redraw()

    def toggle(self) -> None:
        self.collapsed = not self.collapsed
        self.redraw()

    def redraw(self) -> None:
        report = self.report
        self.set_class(report is not None and health(report) == "down", "failing")
        self.set_class(report is not None and health(report) == "busy", "settling")
        self.set_class(self.collapsed, "collapsed")

        if report is None:
            self.update(f"[{MUTED}]loading…[/{MUTED}]")
        elif self.collapsed:
            self.update(summary_line(report))
        else:
            self.update(report_markup(report))
        self.retime()

    def retime(self) -> None:
        age = "refreshing…" if self.refreshing else ago(self.age)
        marker = "▸ " if self.collapsed else ""
        self.border_subtitle = escape(f"{marker}{self.context}  ·  {age}")

    @property
    def age(self) -> float | None:
        if self.report is None:
            return None
        return time.monotonic() - self.report.updated_at


class ReportScreen(Screen):
    BINDINGS = [
        ("escape", "app.pop_screen", "Namespaces"),
        ("up", "move(-1)", "Prev context"),
        ("down", "move(1)", "Next context"),
        ("space,enter", "toggle", "Fold"),
        ("r", "reload_one", "Refresh one"),
        ("R", "reload_all", "Refresh all"),
        ("i", "cycle_interval", "Auto"),
        ("q", "app.quit", "Quit"),
    ]

    def __init__(self, namespace: str) -> None:
        super().__init__()
        self.namespace = namespace
        self.contexts: tuple[str, ...] = ()
        self.last_refresh: float | None = None
        self.interval_index = 0
        self.auto_timer = None
        self.clock_timer = None
        self.generation: dict[str, int] = {}

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(f"namespace [bold]{escape(self.namespace)}[/bold]", id="summary")
        yield VerticalScroll(id="blocks")
        yield Static("loading…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        self.interval_index = app.interval_index
        self.contexts = app.inventory.contexts_with(self.namespace) if app.inventory else ()
        blocks = self.query_one("#blocks", VerticalScroll)
        if not self.contexts:
            blocks.mount(
                Static(f"[{MUTED}]namespace not found in any context[/{MUTED}]", classes="empty")
            )
        for context in self.contexts:
            blocks.mount(
                ContextBlock(context, collapsed=app.collapse.is_collapsed(self.namespace, context))
            )
        self.clock_timer = self.set_interval(1.0, self.retime)
        self.apply_interval()
        self.reload_all()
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

    @property
    def blocks(self) -> list[ContextBlock]:
        return list(self.query(ContextBlock))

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

    def action_toggle(self) -> None:
        block = self.focused_block()
        if block is None:
            return
        block.toggle()
        app: KdApp = self.app  # type: ignore[assignment]
        app.collapse.set_collapsed(self.namespace, block.context, block.collapsed)
        self.update_status()

    def focused_block(self) -> ContextBlock | None:
        return next((block for block in self.blocks if block.has_focus), None)

    def action_reload_one(self) -> None:
        block = self.focused_block()
        if block is not None:
            block.mark_refreshing()
            self.reload_context(block.context)

    def action_reload_all(self) -> None:
        self.reload_all()

    def reload_all(self) -> None:
        for block in self.blocks:
            block.mark_refreshing()
        for context in self.contexts:
            self.reload_context(context)

    def action_cycle_interval(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        self.interval_index = (self.interval_index + 1) % len(REFRESH_INTERVALS)
        app.interval_index = self.interval_index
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
        generation = self.generation.get(context, 0) + 1
        self.generation[context] = generation
        self.fetch_context(context, generation)

    @work(thread=True, group="context", exit_on_error=False)
    def fetch_context(self, context: str, generation: int) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        try:
            report = app.client.report(context, self.namespace)
        except Exception as exc:  # noqa: BLE001 - a broken context must not hang on "refreshing"
            report = ContextReport(context=context, error=str(exc) or exc.__class__.__name__)
        self.app.call_from_thread(self.deliver, report, generation)

    def deliver(self, report: ContextReport, generation: int) -> None:
        """Drop results of superseded requests so a slow reply cannot bury a fresh one."""
        if not self.is_attached or generation != self.generation.get(report.context):
            return
        for block in self.blocks:
            if block.context == report.context:
                block.set_report(report)
        self.last_refresh = time.monotonic()
        self.update_status()

    def retime(self) -> None:
        for block in self.blocks:
            block.retime()
        self.update_status()

    def update_status(self) -> None:
        if not self.is_attached:
            return
        app: KdApp = self.app  # type: ignore[assignment]
        reports = [block.report for block in self.blocks if block.report is not None]
        healthy = [report for report in reports if not report.error]
        broken = {report.context for report in reports if report.error}
        unreachable = set(app.inventory.errors if app.inventory else ()) | broken
        absent = [
            escape(short_context(ctx))
            for ctx in app.scanned_contexts
            if ctx not in self.contexts and ctx not in unreachable
        ]
        auto = f"every {self.interval}s" if self.interval else "off"
        age = ago(None if self.last_refresh is None else time.monotonic() - self.last_refresh)

        status = (
            f"{plural(len(healthy), 'context')} with [bold]{escape(self.namespace)}[/bold]"
            f"  ·  auto-refresh {auto}  ·  updated {age}"
        )
        down = [escape(short_context(ctx)) for ctx in sorted(broken)]
        if down:
            status += f"  ·  [{DEAD}]down: {', '.join(down)}[/{DEAD}]"
        if absent:
            status += f"  ·  [{MUTED}]absent in: {', '.join(absent)}[/{MUTED}]"
        if unreachable - broken:
            names = ", ".join(escape(short_context(ctx)) for ctx in sorted(unreachable - broken))
            status += f"  ·  [{DEAD}]unreachable: {names}[/{DEAD}]"
        self.query_one("#status", Static).update(status)


class KdApp(App[None]):
    CSS_PATH = "styles.tcss"
    TITLE = "kd"

    def __init__(
        self,
        client: KubectlClient,
        namespace: str | None = None,
        contexts: list[str] | None = None,
        collapse: CollapseState | None = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.contexts = contexts
        self.startup_namespace = namespace
        self.inventory: Inventory | None = None
        self.scanned_contexts: tuple[str, ...] = ()
        self.collapse = collapse or CollapseState()
        self.interval_index = REFRESH_INTERVALS.index(DEFAULT_INTERVAL)

    def on_mount(self) -> None:
        self.register_theme(KUBERNETES_THEME)
        self.theme = KUBERNETES_THEME.name
        self.push_screen(NamespaceScreen())
