"""Ảnh phiếu giao → lõi: đọc mã đơn và ngày giao kèm vùng ảnh (Ngày 25).

Sửa B5: ngày `dd-mm-yyyy` trước đây được giữ nguyên chuỗi gốc, phần sau so chuỗi theo thứ tự
từ điển nên chọn sai điều khoản. Hợp đồng anh_phieu chỉ cho phép ngày ISO hoặc None: ngày đọc
được ở bất kỳ dạng quen thuộc nào đều đưa về ISO; không đọc được thì None và hỏi lại.
"""
from __future__ import annotations

import re
from datetime import datetime

_ID = re.compile(r"Mã đơn:\s*(DH-\d{3})\b")
_DATE = re.compile(r"Ngày giao:\s*(\S+)")
_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y")


def to_iso(raw: str) -> str | None:
    """Đưa ngày về ISO `YYYY-MM-DD`; không chắc thì None (không đoán)."""
    raw = raw.strip().rstrip(",.;")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse(blocks: list[dict]) -> dict:
    """Trả slot theo hợp đồng anh_phieu (docs/CONTRACTS.md). """
    out = {"order_id": None, "order_bbox": None, "delivered_date": None, "date_bbox": None,
           "raw_text": [str(b.get("text", "")) for b in blocks], "ask_back": False}
    for b in blocks:
        text = str(b.get("text", ""))
        m = _ID.search(text)
        if m and out["order_id"] is None:
            out["order_id"], out["order_bbox"] = m.group(1), [int(v) for v in b["bbox"]]
        d = _DATE.search(text)
        if d and out["delivered_date"] is None:
            value = to_iso(d.group(1))
            if value is None:                    # nhoè / sai dạng: không giữ chuỗi thô, để hỏi lại
                continue
            out["delivered_date"], out["date_bbox"] = value, [int(v) for v in b["bbox"]]
    out["ask_back"] = out["delivered_date"] is None
    return out
