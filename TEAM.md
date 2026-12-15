# Thành viên và phân công · Day 28 Track 3

- Tên nhóm: Phạm Công Dũng (làm cá nhân)
- Mã nhóm (ghi giống hệt trong `TEAM.txt`): 2A202603428

| Họ và tên | MSHV | Vai | Phần việc |
| --- | --- | --- | --- |
| Phạm Công Dũng (MSHV gốc 2A202603428) | 2202603428 | P1–P5 | Làm một mình, kiêm cả 5 vai: `starter/*.py` (CP1–CP5), sửa B1–B5 trong `product/`, hồ sơ và demo |

| Mã | Vai | Dẫn chặng | Việc chính |
| --- | --- | --- | --- |
| P1 | Trưởng hợp đồng | CP1 (15–55′) | `starter/contracts.py`; mỗi ranh giới có ca đúng, thiếu, độc |
| P2 | Trưởng đo | CP2, CP4 so cặp | `starter/full_chain.py`, `starter/compare.py`; mọi số có k, n, CI |
| P3 | Trưởng quy lỗi | CP3 (90–125′) | `starter/attribution.py`; bảng nhãn trước/sau, lý do chọn chỗ sửa |
| P4 | Trưởng sửa sản phẩm | CP4 (125–170′) | `product/*.py`; mỗi lỗi một commit, chạy lại `all` sau mỗi lỗi |
| P5 | Trưởng hồ sơ và demo, điều phối | CP0, CP5, CP6 | `starter/readiness.py`, `READINESS.md`, `DEMO_SCRIPT.md`; giữ giờ và tag |

Nhóm 4 người: P2 kiêm P5. Nhóm 3 người: P1 kiêm P3, P2 kiêm P5. Ở CP4, cả nhóm cùng đọc bảng quy lỗi; P4 sửa, một người khác đọc lại diff trước khi commit.

Điền tệp này trước phút 15. Cột MSHV chỉ ghi chữ số: `submit-check` dùng nó để tìm `submission/INDIVIDUAL/<MSHV>.md` của từng người, và chữ số cuối chọn lát cắt phân tích cá nhân.

> Ghi chú: MSHV gốc `2A202603428` có chữ cái; cột MSHV chỉ nhận chữ số nên ghi `2202603428` (giống cách `python run.py slice --mshv 2A202603428` bỏ ký tự không phải số). Chữ số cuối = 8 → lát cắt `timeout` (B4). Làm cá nhân theo thoả thuận với coach, nên bảng chỉ có 1 thành viên.
