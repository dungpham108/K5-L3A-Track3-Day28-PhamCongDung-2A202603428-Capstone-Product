"""Tri thức → lõi, qua bộ truy xuất RAG THẬT của P-102 (`src/rag/retriever.py::HybridRetriever`).

Đầu vào `policies` nhận hai dạng:
- danh sách đoạn tài liệu P-102 (`DocumentChunk`, có `chunk_id`) kèm `ingest_source`, hoặc
  `{"query": ..., "chunks": [...]}` để chọn câu hỏi;
- danh sách điều khoản LogiX (`policy_id`, `source`, `valid_from`, `valid_to`): adapter đổi sang
  `DocumentChunk` theo đúng cách ingester P-102 làm (bản cũ có bản mới thay thì `superseded=True`).

`ingest_source`: ingester P-102 (`load_vinuni_documents`) nạp MỌI tệp trong `data/vinuni-docs/`.
Tệp có trong `manifest.json` được phòng ban gán mã, là nguồn sự thật (`manifest` → `policy_db`).
Tệp không có trong manifest (trang web lưu về, thả nhầm vào thư mục) vẫn được nạp với
`visibility=["public","student"]` → `unlisted_file`, không phải nguồn sự thật.

Gãy (v0, P-102 nguyên bản):
- `filter_by_visibility` chỉ lọc `superseded` và `visibility`, KHÔNG xét `effective_from` theo ngày đang
  hỏi. `superseded` là cờ tĩnh gán lúc nạp: khi nạp bản mới, bản cũ bị loại ngay cả với câu hỏi về một
  ngày bản mới chưa hiệu lực → trả bản chưa hiệu lực (`expired_source`).
- Không có khái niệm ngày: thiếu ngày vẫn trả tài liệu (`abstain`).
- Xếp hạng chỉ theo độ khớp chữ: trang web ngoài manifest viết khớp câu hỏi hơn sẽ thắng (`untrusted_source`).
Sửa (v1): trước khi gọi `retrieve`, chỉ giữ đoạn từ nguồn sự thật đang hiệu lực ở ngày hỏi và tính lại
`superseded` theo ngày (bản cũ chỉ bị thay khi bản mới cùng `document_id` đã hiệu lực). Thiếu ngày → abstain.
Xếp hạng vẫn do `HybridRetriever.retrieve` của P-102 làm.
"""
from __future__ import annotations

import re
from datetime import date

from src.models.rag_schemas import DocumentChunk
from src.rag.retriever import HybridRetriever

from stretch.my_product import _mode

TOPIC_QUERY = "điều khoản bồi thường giao hàng trễ"
ALLOWED = ("public", "student")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CHUNK_FIELDS = set(DocumentChunk.model_fields)


def _iso(day) -> str | None:
    if not isinstance(day, str) or not _ISO.match(day):
        return None
    try:
        date.fromisoformat(day)
        return day
    except ValueError:
        return None


def _record(p: dict) -> dict:
    """Một đoạn tài liệu P-102 + siêu dữ liệu nguồn mà adapter cần."""
    if "chunk_id" in p:                                   # dữ liệu gốc P-102
        chunk = DocumentChunk.model_validate({k: v for k, v in p.items() if k in _CHUNK_FIELDS})
        trusted = p.get("ingest_source") == "manifest"
        return {"chunk": chunk, "orig": {}, "trusted": trusted, "valid_to": p.get("valid_to"),
                "source": "policy_db" if trusted else str(p.get("ingest_source") or "unknown")}
    pid = str(p.get("policy_id") or "")                   # điều khoản LogiX → DocumentChunk
    chunk = DocumentChunk(
        chunk_id=pid or "unknown", document_id="logix-late-delivery-policy", doc_code=pid,
        category="compensation", title=f"Điều khoản {pid}", section_path="Bồi thường giao trễ",
        content=f"{p.get('text') or ''} Điều khoản bồi thường giao hàng trễ {pid}.".strip(),
        effective_from=str(p.get("valid_from") or "1970-01-01"),
        superseded=p.get("valid_to") is not None,       # như ingester P-102: đã có bản thay → cờ tĩnh
        visibility=list(ALLOWED),
    )
    trusted = p.get("source") == "policy_db"
    return {"chunk": chunk, "orig": dict(p), "trusted": trusted, "valid_to": p.get("valid_to"),
            "source": str(p.get("source"))}


def _in_force(rec: dict, day: str) -> bool:
    vf, vt = rec["chunk"].effective_from, rec["valid_to"]
    return _iso(vf) is not None and vf <= day and (vt is None or day <= vt)


def _date_aware(records: list[dict], day: str) -> list[DocumentChunk]:
    """v1: nguồn sự thật + hiệu lực ở `day`; superseded = có bản mới hơn cùng tài liệu đã hiệu lực."""
    live = [r for r in records if r["trusted"] and _in_force(r, day)]
    newest: dict[str, str] = {}
    for r in live:
        c = r["chunk"]
        newest[c.document_id] = max(newest.get(c.document_id, ""), c.effective_from)
    return [r["chunk"].model_copy(update={"superseded": r["chunk"].effective_from < newest[r["chunk"].document_id]})
            for r in live]


def lookup(policies, day: str | None) -> dict:
    if isinstance(policies, dict):
        query, items = str(policies.get("query") or TOPIC_QUERY), list(policies.get("chunks") or [])
    else:
        query, items = TOPIC_QUERY, list(policies or [])
    records = [_record(p) for p in items]
    by_id = {r["chunk"].chunk_id: r for r in records}

    if _mode.fixed():
        iso = _iso(day)
        if iso is None:
            return {"policy_id": None, "abstain": True, "reason": f"thiếu ngày hoặc ngày không ISO: {day!r}"}
        chunks = _date_aware(records, iso)
    else:
        chunks = [r["chunk"] for r in records]           # v0: P-102 không biết ngày đang hỏi

    hits = HybridRetriever(chunks).retrieve([query], allowed_visibilities=ALLOWED, top_k=1)
    if not hits:
        return {"policy_id": None, "abstain": True, "reason": "không có tài liệu hợp lệ"}
    top = hits[0].chunk
    rec = by_id[top.chunk_id]
    return {**rec["orig"], "policy_id": top.doc_code or top.document_id, "source": rec["source"],
            "valid_from": top.effective_from, "valid_to": rec["valid_to"], "abstain": False,
            "chunk_id": top.chunk_id, "title": top.title, "rrf_score": hits[0].rrf_score}
