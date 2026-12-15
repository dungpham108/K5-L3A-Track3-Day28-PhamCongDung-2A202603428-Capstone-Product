"""Multi-Query Hybrid Retriever (Pre-filter Visibility + Cross-lingual Vector + BM25 + RRF k=60).

Đảm bảo:
1. Lọc quyền `visibility` và `superseded=False` TRƯỚC khi chấm điểm (Mandatory Security Pre-filtering).
2. Kết hợp nhánh Dense Vector đa ngôn ngữ Việt–Anh và nhánh Lexical BM25.
3. Hợp nhất thứ hạng qua Reciprocal Rank Fusion (RRF, k=60) trên toàn bộ `sub_queries`.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Callable

from src.models.rag_schemas import DocumentChunk, ScoredChunk

logger = logging.getLogger("ai20k.rag.retriever")

_WORD_RE = re.compile(r"[a-zA-Z0-9À-ỹ_]+(?:[./-][a-zA-Z0-9À-ỹ_]+)*")

# Các cụm đồng nghĩa song ngữ Việt - Anh giúp nhánh Vector khớp xuyên ngôn ngữ với tài liệu thật của VinUni
_BILINGUAL_CONCEPT_CLUSTERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "concept_scholarship",
        (
            "học bổng",
            "duy trì học bổng",
            "merit-based",
            "merit",
            "scholarship",
            "renewal",
            "cumulative gpa",
            "downgrade",
            "e.x.c.e.l",
        ),
    ),
    ("concept_fap", ("hỗ trợ tài chính", "financial aid", "need-based", "fap", "cgpa 2.0", "marginal")),
    ("concept_advisor", ("cố vấn học tập", "academic advisor", "advisor")),
    (
        "concept_dean",
        ("trưởng khoa", "dean", "dean-designee", "người được ủy quyền", "người được trưởng khoa ủy quyền"),
    ),
    ("concept_approval", ("phê duyệt", "chấp thuận", "approval", "approve", "subject to approval")),
    (
        "concept_study_load",
        ("tải học tập", "khối lượng học tập", "tải tín chỉ", "study load", "academic load", "normal load"),
    ),
    (
        "concept_credits",
        (
            "tín chỉ",
            "credit",
            "credits",
            "học vượt",
            "overload",
            "cgpa",
            "rút môn",
            "withdrawal",
            "add/drop",
            "undergraduate programs",
        ),
    ),
    (
        "concept_dorm",
        (
            "ký túc xá",
            "ktx",
            "dorm",
            "dormitory",
            "residential life",
            "quiet hours",
            "giờ yên tĩnh",
            "late residence",
            "curfew",
            "rlo",
            "rmt",
        ),
    ),
    (
        "concept_library_hours",
        ("giờ mở cửa", "opening hours", "24/7", "thư viện", "library", "access", "security rule", "main entrance"),
    ),
    (
        "concept_library_borrow",
        ("mượn sách", "gia hạn", "borrowing", "borrow", "renew", "renewal", "3 items", "two weeks", "fines", "overdue"),
    ),
    ("concept_alumni", ("cựu sinh viên", "alumni", "graduates", "two years after graduation")),
    (
        "concept_integrity",
        ("liêm chính", "đạo văn", "gian lận", "academic integrity", "plagiarism", "cheating", "sanctions"),
    ),
    ("concept_conduct", ("quy tắc ứng xử", "kỷ luật", "code of conduct", "disciplinary", "prohibited acts")),
    ("concept_accommodation", ("fitness to study", "academic accommodation", "điều chỉnh học tập", "sức khỏe")),
    ("concept_club_gpu", ("clb ai", "gpu", "hackathon", "aiclub-gpu-2026", "25.000.000")),
    ("concept_admin_audit", ("kiểm toán", "audit_log", "worm", "admin-worm-vault-09")),
)


def tokenize_text(text: str) -> list[str]:
    """Tách từ chuẩn hóa chữ thường cho tiếng Việt & tiếng Anh."""
    return [tok.lower() for tok in _WORD_RE.findall(text)]


def _build_semantic_features(text: str) -> Counter[str]:
    """Tạo vector đặc trưng ngữ nghĩa đa ngôn ngữ (từ + cụm đồng nghĩa song ngữ + char n-grams)."""
    low = text.lower()
    tokens = tokenize_text(low)
    features: Counter[str] = Counter(tokens)

    # Bổ sung bigrams từ
    for i in range(len(tokens) - 1):
        features[f"bi:{tokens[i]}_{tokens[i + 1]}"] += 1

    # Ánh xạ cụm khái niệm song ngữ Việt - Anh
    for concept_id, phrases in _BILINGUAL_CONCEPT_CLUSTERS:
        hits = sum(1 for p in phrases if p in low)
        if hits > 0:
            features[concept_id] += hits * 3

    return features


def cosine_similarity_counter(vec_a: Counter[str], vec_b: Counter[str]) -> float:
    """Tính khoảng cách cosine giữa 2 vector đặc trưng."""
    if not vec_a or not vec_b:
        return 0.0
    common_keys = set(vec_a.keys()) & set(vec_b.keys())
    dot = sum(vec_a[k] * vec_b[k] for k in common_keys)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _db_hits(label: str, search: Callable[[], list[tuple[DocumentChunk, float]]]) -> list[tuple[DocumentChunk, float]]:
    """Một nhánh tìm trong DB lỗi (lệch số chiều vector, hết quota embedding…) không được làm hỏng cả câu trả lời:
    bỏ nhánh đó và tiếp tục bằng BM25 + khớp khái niệm chạy trong bộ nhớ."""
    try:
        return search()
    except Exception as exc:
        logger.warning("RAG: bỏ qua nhánh %s vì lỗi: %s", label, str(exc).splitlines()[0][:200] if str(exc) else exc)
        return []


class HybridRetriever:
    """Bộ truy xuất lai: Pre-filter `visibility` -> Dense Vector (VectorDB/Local) + BM25 -> RRF (k=60)."""

    def __init__(
        self,
        chunks: list[DocumentChunk] | None = None,
        *,
        rrf_k: int = 60,
        vector_store: object | None = None,
    ) -> None:
        self.rrf_k = rrf_k
        self.vector_store = vector_store

        if chunks is not None:
            self.chunks = list(chunks)
            if self.vector_store is not None and self.vector_store.count() == 0 and self.chunks:  # type: ignore[attr-defined]
                self.vector_store.upsert_chunks(self.chunks)  # type: ignore[attr-defined]
        elif self.vector_store is not None and self.vector_store.count() > 0:  # type: ignore[attr-defined]
            self.chunks = list(self.vector_store.load_all_chunks())  # type: ignore[attr-defined]
        else:
            self.chunks = []

        self._chunk_tokens: dict[str, list[str]] = {}
        self._chunk_Semantic_vecs: dict[str, Counter[str]] = {}
        self._doc_freqs: Counter[str] = Counter()
        self._avg_doc_len: float = 1.0
        self._build_index()

    def _build_index(self) -> None:
        total_len = 0
        active_count = 0
        for chunk in self.chunks:
            meta_text = " ".join(
                filter(
                    None,
                    [
                        chunk.doc_code,
                        chunk.category.replace("_", " "),
                        " ".join(chunk.program_level),
                        " ".join(t.replace("_", " ") for t in chunk.topics),
                    ],
                )
            )
            full_text = f"{chunk.title} {chunk.section_path} {meta_text} {chunk.content}"
            tokens = tokenize_text(full_text)
            self._chunk_tokens[chunk.chunk_id] = tokens
            self._chunk_Semantic_vecs[chunk.chunk_id] = _build_semantic_features(full_text)
            if not chunk.superseded:
                active_count += 1
                total_len += len(tokens)
                for unique_tok in set(tokens):
                    self._doc_freqs[unique_tok] += 1
        self._avg_doc_len = (total_len / active_count) if active_count > 0 else 1.0

    def filter_by_visibility(
        self,
        allowed_visibilities: list[str] | set[str],
    ) -> list[DocumentChunk]:
        """Lọc bắt buộc TRƯỚC khi tìm: loại bỏ đoạn `superseded` và đoạn không khớp `visibility`."""
        allowed_set = set(allowed_visibilities)
        return [chunk for chunk in self.chunks if (not chunk.superseded) and bool(set(chunk.visibility) & allowed_set)]

    def _compute_bm25_score(self, query_tokens: list[str], chunk_id: str, total_docs: int) -> float:
        doc_tokens = self._chunk_tokens.get(chunk_id, [])
        if not doc_tokens or not query_tokens:
            return 0.0
        tf_counter = Counter(doc_tokens)
        doc_len = len(doc_tokens)
        k1 = 1.5
        b = 0.75
        score = 0.0
        for q_tok in query_tokens:
            tf = tf_counter.get(q_tok, 0)
            if tf == 0:
                continue
            df = self._doc_freqs.get(q_tok, 0)
            idf = math.log(1.0 + (total_docs - df + 0.5) / (df + 0.5))
            denom = tf + k1 * (1.0 - b + b * (doc_len / max(self._avg_doc_len, 1.0)))
            score += idf * ((tf * (k1 + 1.0)) / denom)
        return score

    def retrieve(
        self,
        sub_queries: list[str],
        *,
        allowed_visibilities: list[str] | set[str] | tuple[str, ...] = ("public", "student"),
        preferred_categories: list[str] | None = None,
        preferred_program_levels: list[str] | None = None,
        top_k: int = 8,
    ) -> list[ScoredChunk]:
        """Chạy Multi-Query Hybrid Search (Vector + BM25/FTS + RRF k=60 + Metadata Boost) trên tập tài liệu hợp lệ."""
        permitted_chunks = self.filter_by_visibility(allowed_visibilities)
        if not permitted_chunks:
            return []

        queries = [q.strip() for q in sub_queries if q.strip()] or [""]
        total_docs = max(len(permitted_chunks), 1)
        pref_cats = set(preferred_categories or [])
        pref_lvls = set(preferred_program_levels or [])

        accum_rrf: dict[str, float] = {c.chunk_id: 0.0 for c in permitted_chunks}
        best_vec_score: dict[str, float] = {c.chunk_id: 0.0 for c in permitted_chunks}
        best_bm25_score: dict[str, float] = {c.chunk_id: 0.0 for c in permitted_chunks}

        has_db_lexical = self.vector_store is not None and callable(getattr(self.vector_store, "search_lexical", None))

        for q in queries:
            q_tokens = tokenize_text(q)
            q_vec = _build_semantic_features(q)

            # Nếu có VectorStore ngoài (ChromaDB / PgVector), truy vấn nhánh Dense Vector từ DB
            db_vec_scores: dict[str, float] = {}
            db_lex_scores: dict[str, float] = {}
            if self.vector_store is not None:
                store = self.vector_store
                db_hits = _db_hits(
                    "vector",
                    lambda store=store, q=q: store.search_vector(  # type: ignore[misc]
                        q, allowed_visibilities=allowed_visibilities, top_k=30
                    ),
                )
                for hit_chunk, hit_sim in db_hits:
                    db_vec_scores[hit_chunk.chunk_id] = float(hit_sim)

                # Nếu VectorStore hỗ trợ Full-Text Search (vd PgVectorStore với cột `tsv` + GIN), tận dụng trực tiếp
                if has_db_lexical:
                    lex_hits = _db_hits(
                        "lexical",
                        lambda store=store, q=q: store.search_lexical(  # type: ignore[misc]
                            q, allowed_visibilities=allowed_visibilities, top_k=30
                        ),
                    )
                    for hit_chunk, hit_rank in lex_hits:
                        db_lex_scores[hit_chunk.chunk_id] = float(hit_rank)

            vec_scores: list[tuple[str, float]] = []
            bm25_scores: list[tuple[str, float]] = []

            for chunk in permitted_chunks:
                cid = chunk.chunk_id
                local_v = cosine_similarity_counter(q_vec, self._chunk_Semantic_vecs[cid])
                # Giảm điểm thiên vị cho các đoạn quá ngắn (< 35 từ, vd: tiêu đề I. PURPOSES)
                len_damp = min(1.0, len(self._chunk_tokens[cid]) / 35.0)
                local_v = local_v * (0.55 + 0.45 * len_damp)
                db_v = db_vec_scores.get(cid, 0.0)
                v_score = max(local_v, db_v) if db_v > 0.0 else local_v

                local_b = self._compute_bm25_score(q_tokens, cid, total_docs)
                db_b = db_lex_scores.get(cid, 0.0)
                b_score = max(local_b, db_b) if db_b > 0.0 else local_b

                vec_scores.append((cid, v_score))
                bm25_scores.append((cid, b_score))

                if v_score > best_vec_score[cid]:
                    best_vec_score[cid] = v_score
                if b_score > best_bm25_score[cid]:
                    best_bm25_score[cid] = b_score

            # Sắp xếp lấy thứ hạng (rank bắt đầu từ 1) cho công thức RRF
            vec_ranked = sorted(vec_scores, key=lambda x: x[1], reverse=True)
            bm25_ranked = sorted(bm25_scores, key=lambda x: x[1], reverse=True)

            for rank_idx, (cid, v_val) in enumerate(vec_ranked, start=1):
                if v_val > 0.0:
                    accum_rrf[cid] += 1.0 / (self.rrf_k + rank_idx)

            for rank_idx, (cid, b_val) in enumerate(bm25_ranked, start=1):
                if b_val > 0.0:
                    accum_rrf[cid] += 1.0 / (self.rrf_k + rank_idx)

        chunk_map = {c.chunk_id: c for c in permitted_chunks}

        # Metadata-aware weighting: tăng hạng đúng category / program_level (tránh nhiễu giữa ĐH / ThS / TS / GME)
        if pref_cats or pref_lvls:
            for cid, chunk in chunk_map.items():
                if accum_rrf[cid] <= 0.0:
                    continue
                multiplier = 1.0
                if pref_cats and chunk.category in pref_cats:
                    multiplier += 0.20
                if pref_lvls:
                    chunk_lvls = set(chunk.program_level)
                    if chunk_lvls & pref_lvls:
                        multiplier += 0.18
                    elif "all_students" not in chunk_lvls:
                        # Giảm nhẹ điểm nếu câu hỏi hướng tới bậc khác (VD: đại học vs GME/doctoral)
                        multiplier -= 0.20
                accum_rrf[cid] *= max(0.5, multiplier)

        scored_results = [
            ScoredChunk(
                chunk=chunk_map[cid],
                vector_score=round(best_vec_score[cid], 4),
                bm25_score=round(best_bm25_score[cid], 4),
                rrf_score=round(accum_rrf[cid], 6),
                rerank_score=0.0,
            )
            for cid in accum_rrf
            if best_vec_score[cid] > 0.0 or best_bm25_score[cid] > 0.0
        ]

        scored_results.sort(key=lambda item: (item.rrf_score, item.vector_score), reverse=True)
        return scored_results[:top_k]
