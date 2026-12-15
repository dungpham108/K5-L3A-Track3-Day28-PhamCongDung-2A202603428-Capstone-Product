"""Tri thức → lõi: tra điều khoản còn hiệu lực ở ngày giao (Ngày 17).

Sửa B3: điều khoản "có hiệu lực" cần HAI mốc `valid_from ≤ ngày ≤ valid_to` (valid_to None = chưa
hết). Trước đây chỉ xét valid_from nên ngày sau 2026-11-01 vẫn lấy LATE-2025. Chỉ `policy_db` là
nguồn sự thật; kết quả không phụ thuộc thứ tự danh sách.
"""
from __future__ import annotations

import re
from datetime import date

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _iso(day) -> str | None:
    if not isinstance(day, str) or not _ISO.match(day):
        return None
    try:
        date.fromisoformat(day)
        return day
    except ValueError:
        return None


def _in_force(p: dict, day: str) -> bool:
    vf, vt = p.get("valid_from"), p.get("valid_to")
    return isinstance(vf, str) and vf <= day and (vt is None or day <= vt)


def lookup(policies: list[dict], day: str | None) -> dict:
    """Trả điều khoản theo hợp đồng tri_thuc (docs/CONTRACTS.md)."""
    if not day:
        return {"policy_id": None, "abstain": True, "reason": "thiếu ngày giao"}
    iso = _iso(day)
    if iso is None:
        return {"policy_id": None, "abstain": True, "reason": f"ngày giao không phải ISO: {day!r}"}
    hits = [p for p in policies if p.get("source") == "policy_db" and _in_force(p, iso)]
    if not hits:
        return {"policy_id": None, "abstain": True, "reason": "không có điều khoản hiệu lực"}
    best = max(hits, key=lambda p: p["valid_from"])      # chồng lấn (nếu có): bản mới nhất
    return {**best, "abstain": False}
