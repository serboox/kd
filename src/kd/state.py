from __future__ import annotations

import json
import os
from pathlib import Path


def default_state_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "kd" / "state.json"


class CollapseState:
    """Remembers which context blocks are collapsed, per namespace, between runs."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_state_path()
        self._collapsed: dict[str, set[str]] = {}
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            return
        collapsed = raw.get("collapsed") if isinstance(raw, dict) else None
        if not isinstance(collapsed, dict):
            return
        self._collapsed = {
            namespace: {context for context in contexts if isinstance(context, str)}
            for namespace, contexts in collapsed.items()
            if isinstance(namespace, str) and isinstance(contexts, list)
        }

    def save(self) -> None:
        payload = {
            "collapsed": {
                namespace: sorted(contexts)
                for namespace, contexts in self._collapsed.items()
                if contexts
            }
        }
        scratch = self.path.with_name(f"{self.path.name}.tmp")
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
