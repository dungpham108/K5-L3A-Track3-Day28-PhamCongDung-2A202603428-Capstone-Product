"""ST1 · Adapter: harness Day 28 bọc 3 phần thật của sản phẩm capstone P-102 (Campus Super-App).

Ba ranh giới thật (mã P-102 chép nguyên văn vào `_p102/`, xem `_p102/PROVENANCE.md`):

- `voice`     → lớp đầu vào của P-102: `guardrails.check_input` + `pii_masker.mask_pii`
- `knowledge` → bộ truy xuất RAG của P-102: `HybridRetriever` (pre-filter visibility/superseded + BM25/RRF)
- `act`       → đường ghi HTTP của P-102: `CampusServiceClient._request_json` (httpx) nối vào TicketServer

`receipt`, `memory`, `decide` dùng lại `product/` (đề cho phép: "có thể chỉ 3 ranh giới thật").

Chế độ: `v0` = hành vi P-102 nguyên bản (trước sửa), `v1` = sau sửa (mặc định).
Đổi bằng biến môi trường `STRETCH_MODE=v0` hoặc `stretch.my_product._mode.set_mode("v0")`.
"""
from __future__ import annotations

import sys
from pathlib import Path

_VENDOR = str(Path(__file__).resolve().parent / "_p102")
if _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)
