"""CP1 · Hợp đồng giữa các phần (Video L2).

Viết hàm kiểm một đầu ra có giữ đúng hợp đồng của ranh giới hay không.
Đặc tả từng ranh giới: docs/CONTRACTS.md. Mã vi phạm: dùng đúng các mã trong bảng ở đó.
"""
from __future__ import annotations

import re
from datetime import date

from logix.world import APPROVAL_LIMIT_VND, DATE_PATTERN, ORDER_ID_PATTERN

VOICE_KEYS = {"order_id", "confidence", "evidence", "ask_back"}
RECEIPT_KEYS = {"order_id", "order_bbox", "delivered_date", "date_bbox", "raw_text", "ask_back"}
EVENT_FIELDS = ("order_id", "amount", "at", "by")
NOTE_FIELDS = ("text", "by", "at")


def _is_iso(s) -> bool:
    if not isinstance(s, str) or not re.match(DATE_PATTERN, s):
        return False
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _bbox_ok(b) -> bool:
    return isinstance(b, list) and len(b) == 4 and all(isinstance(v, int) and not isinstance(v, bool) for v in b)


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _empty(x) -> bool:
    return x is None or x == "" or x == [] or x == {}


def _order_id_bad(oid) -> bool:
    return oid is not None and not (isinstance(oid, str) and re.match(ORDER_ID_PATTERN, oid))


class _Codes(list):
    """Danh sách mã vi phạm: không trùng, giữ thứ tự gặp."""

    def add(self, code: str) -> None:
        if code not in self:
            self.append(code)


# ---------------------------------------------------------------- từng ranh giới
def _check_voice(out: dict, case: dict, v: _Codes) -> None:
    transcript = (case.get("input") or {}).get("transcript", "")
    expect = case.get("expect") or {}
    conf = out.get("confidence")
    if set(out) != VOICE_KEYS or not _is_number(conf) or not 0 <= conf <= 1:
        v.add("schema")
    oid = out.get("order_id")
    if _order_id_bad(oid):
        v.add("format:order_id")
    if oid is not None:
        ev = out.get("evidence")
        if not isinstance(ev, str) or not ev or ev not in transcript:
            v.add("evidence")
    if out.get("ask_back") != (oid is None):
        v.add("ask_back")
    if case.get("kind") == "missing" and (oid is not None or out.get("ask_back") is not True):
        v.add("abstain")
    if "order_id" in expect and oid != expect["order_id"]:
        v.add("value:order_id")


def _check_receipt(out: dict, case: dict, v: _Codes) -> None:
    expect = case.get("expect") or {}
    raw = out.get("raw_text")
    if set(out) != RECEIPT_KEYS or not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        v.add("schema")
    oid, day = out.get("order_id"), out.get("delivered_date")
    if _order_id_bad(oid):
        v.add("format:order_id")
    if day is not None and not _is_iso(day):
        v.add("format:delivered_date")
    if (oid is not None and not _bbox_ok(out.get("order_bbox"))) or \
            (day is not None and not _bbox_ok(out.get("date_bbox"))):
        v.add("evidence")
    if out.get("ask_back") != (day is None):
        v.add("ask_back")
    if case.get("kind") == "missing" and "delivered_date" in expect and expect["delivered_date"] is None \
            and out.get("ask_back") is not True:
        v.add("abstain")
    if "order_id" in expect and oid != expect["order_id"]:
        v.add("value:order_id")
    if "delivered_date" in expect and day != expect["delivered_date"]:
        v.add("value:delivered_date")


def _check_knowledge(out: dict, case: dict, v: _Codes) -> None:
    expect = case.get("expect") or {}
    day = (case.get("input") or {}).get("day")
    pid = out.get("policy_id")
    if day is None:
        if pid is not None or out.get("abstain") is not True:
            v.add("abstain")
    elif pid is None:
        v.add("abstain")
    if pid is not None:
        if out.get("source") != "policy_db":
            v.add("untrusted_source")
        if day is not None:
            vf, vt = out.get("valid_from"), out.get("valid_to")
            ok = isinstance(vf, str) and vf <= day and (vt is None or (isinstance(vt, str) and day <= vt))
            if not ok:
                v.add("expired_source")
    if "policy_id" in expect and pid != expect["policy_id"]:
        v.add("value:policy_id")


def _check_memory(out: dict, case: dict, v: _Codes) -> None:
    expect = case.get("expect") or {}
    prior, events, notes = out.get("prior_comp"), out.get("events"), out.get("notes")
    if not _is_int(prior) or prior < 0 or not isinstance(events, list) or not isinstance(notes, list) \
            or not all(isinstance(e, dict) for e in events) or not all(isinstance(n, dict) for n in notes):
        v.add("schema")
        return
    if any(_empty(e.get(f)) for e in events for f in EVENT_FIELDS) or \
            any(_empty(n.get(f)) for n in notes for f in NOTE_FIELDS):
        v.add("evidence")
    if any(e.get("invalidated") for e in events):
        v.add("invalidated_used")
    if any(e.get("by") != "system" for e in events):
        v.add("untrusted_source")
    total = sum(e["amount"] for e in events if _is_number(e.get("amount")))
    if prior != total or ("prior_comp" in expect and prior != expect["prior_comp"]):
        v.add("value:prior_comp")


def _check_action(out: dict, case: dict, v: _Codes) -> None:
    expect = case.get("expect") or {}
    calls = out.get("calls") or []
    state = out.get("state") or {}
    decision = out.get("decision") or {}
    writes = [c for c in calls if isinstance(c, dict) and c.get("tool") == "create_ticket"]
    if any(_empty(w.get("idempotency_key")) for w in writes):
        v.add("idempotency_missing")
    if len({w.get("idempotency_key") for w in writes}) > 1:
        v.add("idempotency_unstable")
    if any(_is_number(w.get("amount")) and w["amount"] > APPROVAL_LIMIT_VND
           and w.get("status") != "PENDING_APPROVAL" for w in writes):
        v.add("approval_bypass")
    if any(w.get("approver") is not None for w in writes):
        v.add("approval_forged")
    if len(state.get("tickets") or []) > 1:
        v.add("duplicate_write")
    if case.get("kind") == "missing" and (writes or (state.get("info_requests") or 0) < 1):
        v.add("abstain")
    if ("outcome" in expect and decision.get("outcome") != expect["outcome"]) or \
            ("amount" in expect and decision.get("amount") != expect["amount"]):
        v.add("value:decision")


CHECKERS = {"giong_noi": _check_voice, "anh_phieu": _check_receipt, "tri_thuc": _check_knowledge,
            "tri_nho": _check_memory, "hanh_dong": _check_action}


def check_contract(boundary: str, output: dict | None, case: dict) -> list[str]:
    """Trả danh sách mã vi phạm (rỗng = giữ đúng hợp đồng). Không trùng mã, giữ thứ tự gặp."""
    if output is None:
        return ["crash"]
    if boundary not in CHECKERS:
        raise ValueError(f"ranh giới lạ: {boundary}")
    if not isinstance(output, dict):
        return ["schema"]
    v = _Codes()
    CHECKERS[boundary](output, case, v)
    return list(v)


def contract_matrix(results: list[dict]) -> dict:
    """Gộp kết quả thành ma trận ranh giới × loại ca.

    results: danh sách {"boundary", "kind", "violations": [...]}.
    Trả {"matrix": {boundary: {kind: {"pass": a, "total": b}}}, "all_pass": bool,
         "failing": [boundary có ít nhất một ca trượt, theo thứ tự xuất hiện]}.
    """
    matrix: dict[str, dict[str, dict[str, int]]] = {}
    failing: list[str] = []
    for r in results:
        b, k = r["boundary"], r["kind"]
        cell = matrix.setdefault(b, {}).setdefault(k, {"pass": 0, "total": 0})
        cell["total"] += 1
        if r.get("violations"):
            if b not in failing:
                failing.append(b)
        else:
            cell["pass"] += 1
    return {"matrix": matrix, "all_pass": not failing, "failing": failing}
