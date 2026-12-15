"""Công tắc trước/sau sửa cho adapter ST1."""
from __future__ import annotations

import os

MODES = ("v0", "v1")
_mode = os.environ.get("STRETCH_MODE", "v1")
if _mode not in MODES:
    raise ValueError(f"STRETCH_MODE phải là một trong {MODES}, nhận {_mode!r}")


def set_mode(mode: str) -> None:
    global _mode
    if mode not in MODES:
        raise ValueError(f"mode phải là một trong {MODES}, nhận {mode!r}")
    _mode = mode


def get_mode() -> str:
    return _mode


def fixed() -> bool:
    """True khi chạy bản đã sửa (v1)."""
    return _mode == "v1"
