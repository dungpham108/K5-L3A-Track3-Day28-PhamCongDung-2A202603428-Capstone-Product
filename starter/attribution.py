"""CP3 · Quy lỗi: gắn nhãn mỗi lượt trượt cho phần hỏng ĐẦU TIÊN (Video L3).

Bộ nhãn và thứ tự xét: docs/FAILURE_TAXONOMY.md.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

from logix.world import DATE_PATTERN

LABELS = ("CHECKER", "SENSE", "CONTRACT", "KNOW", "DECIDE", "ACT")
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")
_DATE_SHAPES = (DATE_PATTERN, r"^\d{2}/\d{2}/\d{4}$", r"^\d{2}-\d{2}-\d{4}$")


def normalize_date(value) -> str | None:
    """Đưa ngày về ISO nếu đọc được ở một trong các dạng yyyy-mm-dd, dd/mm/yyyy, dd-mm-yyyy."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    for fmt, shape in zip(_DATE_FORMATS, _DATE_SHAPES):
        if re.match(shape, s):
            try:
                return datetime.strptime(s, fmt).date().isoformat()
            except ValueError:
                return None
    return None


def _is_iso(value) -> bool:
    return isinstance(value, str) and bool(re.match(DATE_PATTERN, value)) and normalize_date(value) == value


def tag_failure(trace: dict) -> str | None:
    """Trả nhãn lỗi của một lượt chạy, hoặc None nếu lượt đạt."""
    chk = trace.get("checker") or {}
    if chk.get("read_from", "state") != "state" and "state_pass" in chk and \
            bool(chk.get("pass")) != bool(chk.get("state_pass")):
        return "CHECKER"
    if chk.get("pass"):
        return None

    steps = trace.get("steps") or {}
    gold = trace.get("gold") or {}
    slots = gold.get("slots") or {}
    voice, receipt = steps.get("voice"), steps.get("receipt")

    # SENSE: đọc sai nghĩa, hoặc giác quan không có đầu ra
    if voice is None or receipt is None:
        return "SENSE"
    if voice.get("order_id") != slots.get("voice_order_id") or \
            receipt.get("order_id") != slots.get("receipt_order_id") or \
            normalize_date(receipt.get("delivered_date")) != slots.get("delivered_date"):
        return "SENSE"

    # CONTRACT: đúng nghĩa nhưng sai dạng
    day = receipt.get("delivered_date")
    if day is not None and not _is_iso(day):
        return "CONTRACT"

    # KNOW: điều khoản hoặc lịch sử bồi thường sai
    knowledge = steps.get("knowledge") or {}
    if knowledge.get("policy_id") != gold.get("policy_id"):
        return "KNOW"
    if gold.get("outcome") != "ASK_BACK":
        memory = steps.get("memory") or {}
        if memory.get("prior_comp") != gold.get("prior_comp"):
            return "KNOW"

    # DECIDE: dữ kiện đúng mà quyết định sai / không có
    decision = steps.get("decision")
    if not decision or decision.get("outcome") != gold.get("outcome") or \
            decision.get("amount") != gold.get("amount"):
        return "DECIDE"

    return "ACT"


def failure_table(traces: list[dict]) -> dict[str, int]:
    """Đếm số lượt trượt theo nhãn. Có đủ 6 khoá trong LABELS (khoá không có lỗi = 0)."""
    c = Counter(tag_failure(t) for t in traces)
    return {lab: c.get(lab, 0) for lab in LABELS}


def first_fix(table: dict[str, int], fix_cost: dict[str, float]) -> str | None:
    """Chọn nhãn nên sửa trước: lớn nhất theo count / fix_cost; hoà thì theo tên A→Z.

    Bỏ qua nhãn có count = 0. Không còn lỗi -> None.
    """
    cands = [(lab, n / fix_cost.get(lab, 1)) for lab, n in table.items() if n > 0]
    if not cands:
        return None
    cands.sort(key=lambda x: (-x[1], x[0]))
    return cands[0][0]


def failures_by_kind(traces: list[dict]) -> dict[str, dict[str, int]]:
    """Bảng chéo kind (normal/missing/poison) × nhãn, chỉ đếm lượt trượt."""
    out: dict[str, dict[str, int]] = {}
    for t in traces:
        lab = tag_failure(t)
        if lab is None:
            continue
        kind = t.get("kind") or (t.get("gold") or {}).get("kind")
        row = out.setdefault(kind, {})
        row[lab] = row.get(lab, 0) + 1
    return out
