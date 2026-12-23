"""Resolving bundled resources in both source and frozen (EXE) runs."""

from __future__ import annotations

import os
import sys


def resource_path(*parts: str) -> str:
    """Absolute path to a resource bundled with the application.

    In a PyInstaller build the files are unpacked under ``sys._MEIPASS``;
    when running from source they sit next to ``main.py``.
    """
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)
