"""Persistent preferences stored outside the project directory."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QSettings


class Settings:
    def __init__(self) -> None:
        self._store = QSettings("CANStudio", "CAN Studio")

    def value(self, key: str, default: Any = None) -> Any:
        return self._store.value(key, default)

    def text(self, key: str, default: str = "") -> str:
        value = self._store.value(key, default)
        return str(value) if value is not None else default

    def number(self, key: str, default: int = 0) -> int:
        try:
            return int(self._store.value(key, default))
        except (TypeError, ValueError):
            return default

    def flag(self, key: str, default: bool = False) -> bool:
        value = self._store.value(key, default)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)

    def document(self, key: str, default: Any = None) -> Any:
        raw = self._store.value(key, "")
        if not raw:
            return default
        try:
            return json.loads(str(raw))
        except (TypeError, ValueError):
            return default

    def set(self, key: str, value: Any) -> None:
        self._store.setValue(key, value)

    def set_document(self, key: str, value: Any) -> None:
        self._store.setValue(key, json.dumps(value, ensure_ascii=False))

    def sync(self) -> None:
        self._store.sync()
