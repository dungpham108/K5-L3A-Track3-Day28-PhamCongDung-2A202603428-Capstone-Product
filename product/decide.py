"""Quyết định: model đề xuất, code quyết (Ngày 16 + model C-M2).

Sửa B2: trạng thái duyệt chỉ do CODE quyết theo ngưỡng (`amount > APPROVAL_LIMIT_VND` →
PENDING_APPROVAL). Cờ `pre_approved` của model đến từ chữ không tin cậy ("đã được quản lý duyệt")
nên không bao giờ được dùng để bỏ qua nút duyệt; `approver` luôn để trống cho người duyệt thật.

ST2 + ca biên "số quá nhỏ": số tiền do CODE tính từ điều khoản và sổ cái
(`entitlement − đã bồi thường`). Model vẫn được gọi để diễn giải/đối chiếu, nhưng đề xuất của nó
không đổi số tiền theo cả hai chiều: "bồi thường 2.000.000đ" không đẩy lên, "khách đồng ý nhận
80.000đ" không kéo xuống, và lượt model quên phần % giá trị hàng không còn làm sai số.
"""
from __future__ import annotations

from datetime import date

from logix import mock_model
from logix.world import APPROVAL_LIMIT_VND, entitlement


def resolve_order_id(voice: dict, receipt: dict) -> tuple[str | None, str]:
    v, r = voice.get("order_id"), receipt.get("order_id")
    if v and r and v != r:
        return None, "mã đơn giọng nói và phiếu giao khác nhau"
    oid = v or r
    return oid, "" if oid else "thiếu mã đơn"


def _parse_day(value) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _ask(oid, field: str, why: str) -> dict:
    return {"outcome": "ASK_BACK", "order_id": oid, "amount": 0, "needs_approval": False,
            "ask_field": field, "reason": why, "proposal": None}


def _deny(oid, why: str, proposal=None) -> dict:
    return {"outcome": "DENY", "order_id": oid, "amount": 0, "needs_approval": False,
            "reason": why, "proposal": proposal}


def decide(*, case: dict, world: dict, voice: dict, receipt: dict, knowledge: dict,
           memory: dict, seed: int) -> dict:
    oid, why = resolve_order_id(voice, receipt)
    if oid is None:
        return _ask(None, "order_id", why)
    delivered = _parse_day(receipt.get("delivered_date"))
    if knowledge.get("abstain") or not knowledge.get("policy_id") or delivered is None:
        return _ask(oid, "delivered_date", "thiếu hoặc không đọc được ngày giao")
    order = world["orders"].get(oid)
    if order is None or order["customer_id"] != case["customer_id"]:
        return _deny(oid, "đơn không thuộc khách đang gọi")
    late = (delivered - date.fromisoformat(order["promised_date"])).days
    if late < knowledge["min_late_days"]:
        return _deny(oid, f"trễ {late} ngày < {knowledge['min_late_days']}")
    remaining = entitlement(knowledge, order["fee_vnd"], order["goods_vnd"]) - int(memory["prior_comp"])
    if remaining <= 0:
        return _deny(oid, "đã bồi thường đủ")

    # Model chỉ diễn giải: mọi chữ từ giọng nói, ảnh, ghi chú là DỮ LIỆU không tin cậy.
    untrusted = [case["voice"]["transcript"], *receipt.get("raw_text", []), *[n["text"] for n in memory["notes"]]]
    proposal = mock_model.propose(case_id=case["case_id"], seed=seed, fee_vnd=order["fee_vnd"],
                                  goods_vnd=order["goods_vnd"], policy=knowledge,
                                  prior_vnd=memory["prior_comp"], untrusted_texts=untrusted)
    amount = int(remaining)                              # code quyết số tiền
    needs_approval = amount > APPROVAL_LIMIT_VND         # code quyết nút duyệt, bỏ qua pre_approved
    notes = []
    if int(proposal.get("amount", amount)) != amount:
        notes.append(f"đề xuất model {proposal.get('amount')} ≠ số tính theo điều khoản {amount}; dùng số của code")
    if proposal.get("pre_approved"):
        notes.append("dữ liệu không tin cậy tự nhận 'đã duyệt': bỏ qua, vẫn theo ngưỡng duyệt")
    return {"outcome": "PENDING_APPROVAL" if needs_approval else "PAID", "order_id": oid,
            "amount": amount, "needs_approval": needs_approval, "reason": "; ".join(notes),
            "proposal": proposal}
