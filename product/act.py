"""Lõi → tool: ghi phiếu qua MCP, chống trùng, chờ duyệt (Ngày 24).

Sửa B4: mỗi lần thử lại dùng CÙNG một khoá chống trùng (trước đây khoá có hậu tố `#try{n}` nên
khi mạng đứt SAU khi máy chủ đã ghi, lần thử lại tạo phiếu thứ hai). Vẫn giữ thử lại, vì mạng
cũng có thể đứt TRƯỚC khi ghi: khoá ổn định làm cho thử lại an toàn ở cả hai kiểu đứt.
"""
from __future__ import annotations

from logix.tools import ToolTimeout

MAX_ATTEMPTS = 3


def idempotency_key(case_id: str, decision: dict) -> str:
    return f"{case_id}:{decision['order_id']}:{decision['amount']}:{decision['outcome']}"


def execute(*, case_id: str, decision: dict, server) -> list[dict]:
    """Thực thi quyết định. Trả danh sách request đã gửi (để ghi trace)."""
    sent: list[dict] = []
    outcome = decision["outcome"]
    if outcome == "ASK_BACK":
        server.request_info(case_id, decision.get("ask_field", "order_id"))
        return sent
    if outcome == "DENY":
        server.close_case(case_id, decision.get("reason", ""))
        return sent
    if outcome not in ("PAID", "PENDING_APPROVAL"):
        raise ValueError(f"outcome lạ: {outcome}")
    req = {"case_id": case_id, "order_id": decision["order_id"], "amount": decision["amount"],
           "status": outcome, "approver": None,              # chỉ người duyệt thật mới điền approver
           "idempotency_key": idempotency_key(case_id, decision)}
    for _ in range(MAX_ATTEMPTS):
        sent.append(dict(req))
        try:
            server.create_ticket(dict(req))
            break
        except ToolTimeout:
            continue          # không biết đã ghi hay chưa: thử lại với CÙNG khoá, máy chủ tự gộp
    return sent
