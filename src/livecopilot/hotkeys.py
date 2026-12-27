"""Global hotkeys (Windows via the ``keyboard`` package)."""
from __future__ import annotations

import sys
from typing import Callable, Dict, List

_ALIASES = {
    "control": "ctrl",
    "return": "enter",
    "option": "alt",
    "cmd": "windows",
    "command": "windows",
    "super": "windows",
}


def normalize_combo(combo: str) -> str:
    parts = [p.strip().lower() for p in (combo or "").split("+") if p.strip()]
    parts = [_ALIASES.get(p, p) for p in parts]
    return "+".join(parts)


class HotkeyManager:
    def __init__(self) -> None:
        self._handles: List[object] = []
        self._kb = None
        self.available: bool = False
        try:
            import keyboard  # type: ignore

            self._kb = keyboard
            self.available = True
        except Exception:
            self.available = False

    def register(self, combo: str, callback: Callable[[], None]) -> bool:
        if not self.available:
            return False
        try:
            handle = self._kb.add_hotkey(normalize_combo(combo), callback, suppress=False)
            self._handles.append(handle)
            return True
        except Exception:
            return False

    def register_many(self, mapping: Dict[str, str], callbacks: Dict[str, Callable[[], None]]) -> List[str]:
        """Register ``name -> combo``; returns the names that failed."""
        failed: List[str] = []
        for name, combo in mapping.items():
            cb = callbacks.get(name)
            if cb is None:
                continue
            if not self.register(combo, cb):
                failed.append(name)
        return failed

    def stop(self) -> None:
        if not self.available:
            return
        try:
            self._kb.unhook_all_hotkeys()
        except Exception:
            pass
        self._handles.clear()
