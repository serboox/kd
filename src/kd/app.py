from __future__ import annotations

from dataclasses import dataclass

from rich.markup import escape
from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, OptionList, Static
from textual.widgets.option_list import Option

from .kube import Inventory, KubectlClient, KubectlError, short_context
from .render import report_markup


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


class ReportScreen(Screen):
    BINDINGS = [
        ("escape", "app.pop_screen", "Namespaces"),
        ("r", "reload", "Refresh"),
        ("q", "app.quit", "Quit"),
    ]

    def __init__(self, namespace: str) -> None:
        super().__init__()
        self.namespace = namespace

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(f"namespace [bold]{escape(self.namespace)}[/bold]", id="summary")
        yield VerticalScroll(id="blocks")
        yield Static("loading…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.load()

    def action_reload(self) -> None:
        self.query_one("#status", Static).update("loading…")
        self.load()

    @work(thread=True, exclusive=True)
    def load(self) -> None:
        app: KdApp = self.app  # type: ignore[assignment]
        contexts = app.inventory.contexts_with(self.namespace) if app.inventory else ()
        try:
            reports = app.client.reports(contexts, self.namespace)
        except (KubectlError, OSError) as exc:
            self.app.call_from_thread(self.fail, str(exc))
            return
        self.app.call_from_thread(self.show, reports)

    def fail(self, message: str) -> None:
        if not self.is_attached:
            return
        self.query_one("#status", Static).update(f"[red]{escape(message)}[/red]")

    def show(self, reports) -> None:
        if not self.is_attached:
            return
        app: KdApp = self.app  # type: ignore[assignment]
        blocks = self.query_one("#blocks", VerticalScroll)
        blocks.remove_children()

        if not reports:
            blocks.mount(Static("[dim]namespace not found in any context[/dim]", classes="empty"))
        for report in reports:
            block = Static(report_markup(report), classes="block")
            block.border_title = escape(short_context(report.context))
            block.border_subtitle = escape(report.context)
            blocks.mount(block)

        healthy = [report for report in reports if not report.error]
        matched = {report.context for report in reports}
        broken = {report.context for report in reports if report.error}
        unreachable = set(app.inventory.errors if app.inventory else ()) | broken
        absent = [
            escape(short_context(ctx))
            for ctx in app.scanned_contexts
            if ctx not in matched and ctx not in unreachable
        ]
        status = f"{plural(len(healthy), 'context')} with [bold]{escape(self.namespace)}[/bold]"
        if absent:
            status += f"  ·  [dim]absent in: {', '.join(absent)}[/dim]"
        if unreachable:
            names = ", ".join(escape(short_context(ctx)) for ctx in sorted(unreachable))
            status += f"  ·  [red]unreachable: {names}[/red]"
        self.query_one("#status", Static).update(status)


class KdApp(App[None]):
    CSS_PATH = "styles.tcss"
    TITLE = "kd"

    def __init__(
        self,
        client: KubectlClient,
        namespace: str | None = None,
        contexts: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.contexts = contexts
        self.startup_namespace = namespace
        self.inventory: Inventory | None = None
        self.scanned_contexts: tuple[str, ...] = ()

    def on_mount(self) -> None:
        self.push_screen(NamespaceScreen())
