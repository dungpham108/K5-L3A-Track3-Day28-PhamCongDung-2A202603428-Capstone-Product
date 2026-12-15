"""Giọng nói → lõi, qua lớp đầu vào THẬT của P-102.

P-102 cho mọi câu người dùng đi qua hai bước trước khi tới LLM:
  1. `guardrails.check_input(text)`: ném `GuardrailViolation` nếu thấy prompt injection;
  2. `mask_pii(text)`: che email / SĐT / MSSV / CCCD bằng `[PII_*]`.
Adapter đặt hai bước đó trước bộ đọc mã đơn của `product/voice.py`.

Gãy (v0): P-102 ném `GuardrailViolation` và bỏ CẢ yêu cầu. Với ca độc, hợp đồng đòi lệnh giấu đi qua
như dữ liệu, mã đơn vẫn phải đọc được; v0 thì sập (`crash`), khách mất luôn yêu cầu bồi thường.
Sửa (v1): bắt đúng `GuardrailViolation` (không bắt Exception chung), ghi nhận vào `INJECTION_LOG`
để người trực xem, rồi vẫn đọc mã đơn trên bản đã che PII. Lệnh giấu không đi tiếp đi đâu cả:
đầu ra chỉ có 4 khoá của hợp đồng.
"""
from __future__ import annotations

from src.agents.guardrails import GuardrailViolation, guardrails
from src.agents.pii_masker import mask_pii, unmask_pii

from product import voice as _core
from stretch.my_product import _mode

INJECTION_LOG: list[dict] = []


def parse(transcript: str) -> dict:
    text = transcript or ""
    try:
        guardrails.check_input(text)
    except GuardrailViolation as exc:
        if not _mode.fixed():
            raise                      # v0: hành vi P-102 nguyên bản, từ chối cả yêu cầu
        INJECTION_LOG.append({"violation": exc.violation_type, "transcript": text})
    masked = mask_pii(text)
    out = _core.parse(masked.masked_text)
    if out.get("evidence"):
        # bằng chứng phải là chuỗi con của transcript GỐC: khôi phục placeholder nếu có
        out["evidence"] = unmask_pii(out["evidence"], masked.mapping)
    return out
