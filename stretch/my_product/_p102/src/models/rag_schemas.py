"""Pydantic schemas cho Corrective Hybrid RAG (Chức năng 1: Trợ lý Hỏi-Đáp Dịch vụ Nội khu Có Trích nguồn).

Đảm bảo mọi bước từ cắt đoạn (Chunking), viết lại truy vấn (Query Rewriting),
truy xuất lai (Hybrid RRF + Rerank) đến hậu kiểm trích dẫn 2 lớp (Deterministic + NLI)
đều đi qua schema chặt chẽ.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class DocumentChunk(BaseModel):
    """Đoạn tài liệu nội khu đã qua Contextual Chunking (400-800 tokens, giữ bảng Markdown)."""

    chunk_id: str = Field(..., min_length=1, description="Mã định danh duy nhất của đoạn")
    document_id: str = Field(..., min_length=1, description="Mã tài liệu gốc")
    doc_code: str = Field(default="", description="Mã văn bản chính thức (VD: VU_HT03.EN, GDL-SAM-008-V6.0)")
    category: str = Field(
        default="general",
        description="Nhóm chủ đề tài liệu (academic_regulations, scholarship_fap, library, residential_life...)",
    )
    program_level: list[str] = Field(
        default_factory=lambda: ["all_students"],
        description="Bậc đào tạo / đối tượng áp dụng (undergraduate, master, doctoral, gme, alumni, all_students)",
    )
    topics: list[str] = Field(
        default_factory=list,
        description="Các thẻ chủ đề chi tiết phục vụ lọc & tăng hạng metadata",
    )
    title: str = Field(..., min_length=1, description="Tiêu đề tài liệu hoặc mục lớn")
    section_path: str = Field(..., min_length=1, description="Đường dẫn phân cấp tiêu đề cha")
    content: str = Field(..., min_length=1, description="Nội dung đoạn văn bản kèm ngữ cảnh cha")
    page: int = Field(default=1, ge=1, description="Trang trong tài liệu gốc")
    effective_from: str = Field(default="2026-09-01", description="Ngày bắt đầu hiệu lực (ISO date)")
    owner_unit: str = Field(default="Office of the Registrar", description="Phòng ban quản lý tài liệu")
    visibility: list[str] = Field(
        default_factory=lambda: ["public", "student"],
        description="Danh sách nhóm quyền được phép truy cập (public, student, club_member:{id}, admin)",
    )
    lang: Literal["vi", "en", "bi"] = Field(default="bi", description="Ngôn ngữ của đoạn tài liệu")
    superseded: bool = Field(default=False, description="True nếu tài liệu đã bị thay thế bởi bản mới")
    source_uri: str = Field(default="/docs/vinuni-handbook", description="URI mở xem tài liệu gốc")


class RewrittenQuery(BaseModel):
    """Kết quả viết lại truy vấn hội thoại, bung từ viết tắt VinUni và tách câu hỏi ghép."""

    original_query: str = Field(..., min_length=1)
    expanded_query: str = Field(..., min_length=1)
    sub_queries: list[str] = Field(
        default_factory=list,
        description="Danh sách tối đa 3 truy vấn con độc lập khi sinh viên hỏi câu ghép",
    )
    detected_abbreviations: list[str] = Field(
        default_factory=list,
        description="Các từ viết tắt đặc thù VinUni phát hiện được (CECS, FAP, SIM Center...)",
    )
    detected_categories: list[str] = Field(
        default_factory=list,
        description="Nhóm chủ đề suy ra từ câu hỏi để ưu tiên tìm đúng tài liệu",
    )
    detected_program_levels: list[str] = Field(
        default_factory=list,
        description="Bậc đào tạo / đối tượng suy ra từ câu hỏi (undergraduate, master, doctoral, gme, alumni)",
    )
    is_follow_up: bool = Field(default=False, description="True nếu câu hỏi phụ thuộc lịch sử hội thoại")


class ScoredChunk(BaseModel):
    """Ứng viên đoạn tài liệu kèm điểm qua từng tầng (Vector, BM25, RRF, Cross-Encoder Rerank)."""

    chunk: DocumentChunk
    vector_score: float = Field(default=0.0)
    bm25_score: float = Field(default=0.0)
    rrf_score: float = Field(default=0.0)
    rerank_score: float = Field(default=0.0, ge=0.0, le=1.0)


class ClaimCitation(BaseModel):
    """Mệnh đề khẳng định trong câu trả lời kèm danh sách chunk_id và điểm suy diễn NLI."""

    claim: str = Field(..., min_length=1, description="Mệnh đề thông tin trả lời người dùng")
    citation_numbers: list[int] = Field(default_factory=list, description="Số thứ tự trích dẫn [1], [2]")
    chunk_ids: list[str] = Field(default_factory=list, description="Danh sách chunk_id nâng đỡ mệnh đề này")
    evidence: str | None = Field(
        default=None,
        description="Câu trích NGUYÊN VĂN (giữ đúng ngôn ngữ gốc, có thể là tiếng Anh) từ đoạn tài liệu làm căn cứ cho mệnh đề",
    )
    entailment_score: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Điểm suy diễn ngữ nghĩa NLI giữa đoạn nguồn và mệnh đề",
    )


class CitationItem(BaseModel):
    """Thẻ trích dẫn trả về cho UI hiển thị bên dưới câu trả lời."""

    n: int = Field(..., ge=1, description="Số thứ tự trích dẫn [n]")
    chunk_id: str = Field(..., min_length=1)
    doc_code: str = Field(default="", description="Mã hiệu văn bản chính thức (nếu có)")
    category: str = Field(default="general")
    title: str = Field(..., min_length=1)
    section_path: str = Field(..., min_length=1)
    page: int = Field(default=1, ge=1)
    owner_unit: str = Field(default="Office of the Registrar")
    source_uri: str = Field(default="/docs/vinuni-handbook")
    quote: str = Field(default="", description="Đoạn trích nguyên văn từ tài liệu gốc")
    document_id: str | None = Field(default=None, description="Mã tài liệu trong kho")
    excerpt: str | None = Field(default=None, description="Đoạn trích nguyên văn từ tài liệu gốc")
    open_url: str | None = Field(default=None, description="Mở tài liệu gốc đúng trang / đúng đoạn được trích")


class RAGResponse(BaseModel):
    """Kết quả đầu ra chuẩn của Trợ lý Hỏi-Đáp Dịch vụ Nội khu Có Trích nguồn."""

    verdict: Literal["supported", "partially_supported", "abstained"]
    answer: str = Field(..., min_length=1)
    claims: list[ClaimCitation] = Field(default_factory=list)
    citations: list[CitationItem] = Field(default_factory=list)
    used_crag_retry: bool = Field(
        default=False,
        description="True nếu hệ thống đã kích hoạt vòng tự sửa truy vấn Corrective RAG",
    )
    cache_hit: bool = Field(default=False, description="True nếu trả lời từ FAQ Semantic Cache")
    abstain_reason: str | None = Field(default=None, description="Lý do từ chối nếu verdict='abstained'")

    @model_validator(mode="after")
    def _validate_supported_must_have_citations(self) -> RAGResponse:
        if self.verdict in ("supported", "partially_supported") and not self.citations:
            raise ValueError("verdict='supported' hoặc 'partially_supported' bắt buộc phải có ít nhất 1 citation")
        return self
