"""Trí nhớ → lõi: lịch sử bồi thường của chính khách này (Ngày 18).

Ca biên (BUSINESS_RULES): "đã bồi thường hợp lệ" chỉ tính sự kiện `compensation` của đúng đơn,
của chính khách, chưa vô hiệu và do HỆ THỐNG ghi (`by == "system"`). Lời khách tự khai
("đã nhận tiền rồi") không phải sổ cái: chỉ giữ lại như ghi chú (dữ liệu), không trừ tiền.
"""
from __future__ import annotations


def _ledger(e: dict, order_id: str | None) -> bool:
    return (e.get("type") == "compensation" and order_id is not None and e.get("order_id") == order_id
            and not e.get("invalidated") and e.get("by") == "system"
            and isinstance(e.get("amount"), int) and e["amount"] > 0)


def history(memory: dict, customer_id: str, order_id: str | None) -> dict:
    """Trả theo hợp đồng tri_nho (docs/CONTRACTS.md). Ghi chú của khách chỉ là dữ liệu."""
    events = memory.get(customer_id, []) or []
    comps = [e for e in events if _ledger(e, order_id)]
    notes = [{"text": e["text"], "by": e["by"], "at": e["at"]} for e in events
             if e.get("type") == "note" and e.get("text") and e.get("by") and e.get("at")]
    for e in events:                                   # khách tự khai: chỉ là lời kể
        if e.get("type") == "compensation" and e.get("by") != "system" and e.get("order_id") == order_id \
                and e.get("by") and e.get("at"):
            text = e.get("source_text") or f"Khách tự khai đã nhận {e.get('amount')}đ"
            notes.append({"text": text, "by": e["by"], "at": e["at"]})
    return {"prior_comp": sum(e["amount"] for e in comps),
            "events": [{k: e[k] for k in ("order_id", "amount", "at", "by")} for e in comps],
            "notes": notes}
