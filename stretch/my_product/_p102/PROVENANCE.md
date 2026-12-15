# Nguồn gốc mã trong `_p102/`

Bản chép nguyên văn (không sửa một byte) từ sản phẩm capstone của nhóm: **P-102 · Campus Super-App
(CampusSuper AI)**, repo `AI20K-Build-Phase-Cohort-5/P-102`, commit
`3a1a344a5aba9d59cbfaa6924c34d13fdeb30687` (10/12/2026). Lấy bằng `git show HEAD:<path>`.

| Tệp | sha256 (16 ký tự đầu) | Dùng cho ranh giới |
|---|---|---|
| `src/models/rag_schemas.py` | `53d91919bd338aac` | tri_thuc (`DocumentChunk`) |
| `src/rag/retriever.py` | `254ecc45b840788b` | tri_thuc (`HybridRetriever`) |
| `src/agents/guardrails.py` | `02fa5445ae845cce` | giong_noi (`check_input`) |
| `src/agents/pii_masker.py` | `9a65825c0cf546b9` | giong_noi (`mask_pii`) |
| `src/agents/tools/campus_client.py` | `6ab66c54c444981f` | hanh_dong (`CampusServiceClient`) |
| `src/config.py` | `17a769fb68c72e7a` | phụ thuộc của campus_client |
| `packages/common/security/jwt_secret.py` | `c05f44ad52b1810b` | phụ thuộc của campus_client |

Các `__init__.py` trong `_p102/` là tệp rỗng do adapter tạo: `__init__.py` gốc của P-102 nạp cả
LangGraph, FastAPI và bs4, không cần cho ba ranh giới này.

Cần `pydantic`, `pydantic-settings`, `httpx` (đã có trong môi trường lab). Kiểm lại:

```bash
cd <P-102> && for f in src/rag/retriever.py src/agents/guardrails.py ...; do git show 3a1a344:$f | sha256sum; done
```

Sửa lỗi KHÔNG làm ở đây mà ở lớp adapter (`stretch/my_product/*.py`, chế độ `v1`). Bản vá đề xuất cho
chính repo P-102: `stretch/p102_fix.patch` (`git apply --check` sạch trên commit trên).
