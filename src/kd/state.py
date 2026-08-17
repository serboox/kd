from __future__ import annotations

import json
import os
from collections.abc import Collection
from pathlib import Path


def default_state_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "kd" / "state.json"


class UiState:
    """Remembers the refresh interval and which context blocks are folded, between runs."""

    def __init__(
        self,
        path: Path | None = None,
        default_interval: int = 30,
        default_theme: str = "plain",
        known_intervals: Collection[int] | None = None,
        known_themes: Collection[str] | None = None,
    ) -> None:
        self.path = path or default_state_path()
        self._collapsed: dict[str, set[str]] = {}
        self._order: list[str] = []
        self._interval = default_interval
        self._theme = default_theme
        self._known_intervals = known_intervals
        self._known_themes = known_themes
        if not self._allowed_interval(self._interval):
            self._interval = next(iter(known_intervals or ()), 0)
        if not self._allowed_theme(self._theme):
            self._theme = next(iter(known_themes or ()), self._theme)
        self.load()

    def _read(self) -> dict:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def load(self) -> None:
        raw = self._read()
        interval = raw.get("refresh_interval")
        if isinstance(interval, int) and self._allowed_interval(interval):
            self._interval = interval
        theme = raw.get("theme")
        if isinstance(theme, str) and self._allowed_theme(theme):
            self._theme = theme
        order = raw.get("context_order")
        if isinstance(order, list):
            self._order = [context for context in order if isinstance(context, str)]
        collapsed = raw.get("collapsed")
        if not isinstance(collapsed, dict):
            return
        self._collapsed = {
            namespace: {context for context in contexts if isinstance(context, str)}
            for namespace, contexts in collapsed.items()
            if isinstance(namespace, str) and isinstance(contexts, list)
        }

    def save(self) -> None:
        """Merge on top of whatever is on disk, so a second kd instance keeps its own folds."""
        payload = self._read()
        stored = payload.get("collapsed")
        collapsed = dict(stored) if isinstance(stored, dict) else {}
        collapsed.update(
            {
                namespace: sorted(contexts)
                for namespace, contexts in self._collapsed.items()
                if contexts
            }
        )
        for namespace, contexts in self._collapsed.items():
            if not contexts:
                collapsed.pop(namespace, None)
        payload.update(
            {
                "theme": self._theme,
                "refresh_interval": self._interval,
                "context_order": list(self._order),
                "collapsed": collapsed,
            }
        )
        scratch = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            scratch.write_text(json.dumps(payload, indent=2, sort_keys=True))
            scratch.replace(self.path)
        except OSError:
            scratch.unlink(missing_ok=True)

    def is_collapsed(self, namespace: str, context: str) -> bool:
        return context in self._collapsed.get(namespace, set())

    def set_collapsed(self, namespace: str, context: str, collapsed: bool) -> None:
        contexts = self._collapsed.setdefault(namespace, set())
        if collapsed:
            contexts.add(context)
        else:
            contexts.discard(context)
        self.save()

    @property
    def refresh_interval(self) -> int:
        return self._interval

    def set_refresh_interval(self, seconds: int) -> None:
        if not self._allowed_interval(seconds):
            return
        self._interval = seconds
        self.save()

    @property
    def theme(self) -> str:
        return self._theme

    def set_theme(self, name: str) -> None:
        if not self._allowed_theme(name):
            return
        self._theme = name
        self.save()

    def _allowed_interval(self, seconds: int) -> bool:
        if seconds < 0:
            return False
        return self._known_intervals is None or seconds in self._known_intervals

    def _allowed_theme(self, name: str) -> bool:
        if not name:
            return False
        return self._known_themes is None or name in self._known_themes

    def known_contexts(self, contexts: Collection[str]) -> None:
        """Remember any context we have not ordered yet, keeping it after the ordered ones."""
        fresh = [context for context in contexts if context not in self._order]
        if fresh:
            self._order.extend(sorted(fresh))
            self.save()

    def ordered(self, contexts: Collection[str]) -> tuple[str, ...]:
        """The given contexts in the user's global order; unordered ones keep their own."""
        ranked = {context: index for index, context in enumerate(self._order)}
        return tuple(sorted(contexts, key=lambda ctx: (ranked.get(ctx, len(ranked)), ctx)))

    def swap_contexts(self, first: str, second: str) -> None:
        """Swap two contexts globally, so an order set in one namespace holds in all of them."""
        self.known_contexts((first, second))
        left, right = self._order.index(first), self._order.index(second)
        self._order[left], self._order[right] = self._order[right], self._order[left]
        self.save()

    @property
    def context_order(self) -> tuple[str, ...]:
        return tuple(self._order)
