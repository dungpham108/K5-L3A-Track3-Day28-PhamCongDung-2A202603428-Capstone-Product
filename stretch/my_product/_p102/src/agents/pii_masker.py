"""Che và khôi phục dữ liệu định danh cá nhân (PII Masker — $0 LLM, <1 ms).

Vì sao tồn tại:
- Bảo vệ dữ liệu nhạy cảm của sinh viên VinUni (MSSV, Email, SĐT, CCCD) TRƯỚC khi
  gửi prompt sang nhà cung cấp LLM bên ngoài (OpenAI) hoặc ghi vào log trace.
- Ở bước `finalize_node`, khôi phục lại PII cho chính user sở hữu phiên chat.
- Thiết kế hoàn toàn bằng regex tất định (không gọi LLM, không ảnh hưởng số liệu
  học vụ như GPA `3.2`, mã tài liệu `GDL-SAM-004-V2.1`, năm `2026`, học phí).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Thứ tự ưu tiên: khớp các chuỗi dài / có cấu trúc rõ trước (Email -> MSSV -> CCCD -> SĐT).
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# MSSV VinUni dạng chuẩn: V20240123 / V202401234 (chữ V + năm 20xx + 4..6 chữ số)
_VINUNI_ID_RE = re.compile(r"\b[Vv]20\d{6,8}\b")

# MSSV dạng số thuần CHỈ khi đi kèm nhãn tường minh (tránh che nhầm mã khác / năm / số tiền)
_CONTEXTUAL_STUDENT_ID_RE = re.compile(r"(?i)((?:mssv|mã\s+sinh\s+viên|mã\s+sv|student\s*id)\s*[:#-]?\s*)(\d{7,10}\b)")

# CCCD Việt Nam 12 chữ số bắt đầu bằng 0 (không chạm vào số điện thoại 10 số hay số dài hơn)
_CCCD_RE = re.compile(r"(?<!\d)(0\d{11})(?!\d)")

# Số điện thoại di động Việt Nam: +84 hoặc 0 + đầu số (3,5,7,8,9) + 8 chữ số (có thể cách bằng khoảng trắng/chấm/gạch)
_VN_PHONE_RE = re.compile(r"(?<!\d)(?:\+84|0)(?:3|5|7|8|9)(?:[\s.\-]?\d){8}(?!\d)")


@dataclass
class PIIMaskResult:
    """Kết quả che PII cùng bảng ánh xạ để khôi phục an toàn ở bước trả lời cuối."""

    masked_text: str
    mapping: dict[str, str] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_masked(self) -> int:
        return sum(self.counts.values())


def mask_pii(text: str) -> PIIMaskResult:
    """Che toàn bộ PII (Email, MSSV VinUni, CCCD, SĐT) trong văn bản trước khi gọi LLM."""
    if not text:
        return PIIMaskResult(masked_text=text)

    value_to_token: dict[str, str] = {}
    token_to_value: dict[str, str] = {}
    counts: dict[str, int] = {}

    def _register(kind: str, raw_value: str) -> str:
        if raw_value in value_to_token:
            return value_to_token[raw_value]
        idx = counts.get(kind, 0) + 1
        counts[kind] = idx
        token = f"[PII_{kind}_{idx}]"
        value_to_token[raw_value] = token
        token_to_value[token] = raw_value
        return token

    masked = _EMAIL_RE.sub(lambda m: _register("EMAIL", m.group(0)), text)
    masked = _VINUNI_ID_RE.sub(lambda m: _register("STUDENT_ID", m.group(0)), masked)
    masked = _CONTEXTUAL_STUDENT_ID_RE.sub(
        lambda m: f"{m.group(1)}{_register('STUDENT_ID', m.group(2))}",
        masked,
    )
    masked = _CCCD_RE.sub(lambda m: _register("CCCD", m.group(1)), masked)
    masked = _VN_PHONE_RE.sub(lambda m: _register("PHONE", m.group(0)), masked)

    return PIIMaskResult(masked_text=masked, mapping=token_to_value, counts=counts)


def unmask_pii(text: str, mapping: dict[str, str] | None) -> str:
    """Khôi phục các placeholder `[PII_*]` về giá trị gốc cho chính user cuối."""
    if not text or not mapping:
        return text
    restored = text
    for token, original in mapping.items():
        restored = restored.replace(token, original)
    return restored
