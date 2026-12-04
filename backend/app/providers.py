"""Repair provider interface and mode selection.

Offline mode is always available. Kiro Crew is optional: it is only loaded when ENABLE_KIRO_CREW=true AND the
adapter module imports cleanly. If either condition fails, callers silently get the offline provider.
"""
from __future__ import annotations

import importlib
import logging
import os
import sys
from abc import ABC, abstractmethod
from pathlib import Path

log = logging.getLogger("necrospool.providers")
BACKEND_DIR = str(Path(__file__).resolve().parents[1])


class RepairProvider(ABC):
    name = "base"

    @abstractmethod
    def explain(self, dump: dict) -> dict:
        """Return {'mode', 'provider', 'analysis': {title, lines, fix}, 'stack_trace', 'line_notes'}."""

    @abstractmethod
    def repair(self, dump: dict) -> dict:
        """Return {'dump_id','target','lang','verified','verdict','patched','diff','log','pending',...}."""

    def poll(self, dump_id: str) -> dict:
        return {"status": "ready", "provider": self.name}


def crew_enabled() -> bool:
    return os.environ.get("ENABLE_KIRO_CREW", "false").strip().lower() in ("1", "true", "yes", "on")


def load_crew() -> RepairProvider | None:
    """The Kiro Crew provider, or None when disabled, missing or broken."""
    if not crew_enabled():
        return None
    if BACKEND_DIR not in sys.path:
        sys.path.append(BACKEND_DIR)
    try:
        return importlib.import_module("adapters.kiro_crew_adapter").create_provider()
    except Exception as e:  # ImportError, or any adapter bug: never take the app down
        log.warning("Kiro Crew adapter unavailable (%s); using Offline mode", e)
        return None


def get_provider(mode: str | None) -> tuple[RepairProvider, str, str | None]:
    """Returns (provider, effective_mode, note). Falls back to offline whenever Crew is not usable."""
    from .offline import OfflineProvider
    if mode == "crew":
        crew = load_crew()
        if crew:
            return crew, "crew", None
        return OfflineProvider(), "offline", "Kiro Crew is not available; using Offline mode."
    return OfflineProvider(), "offline", None
