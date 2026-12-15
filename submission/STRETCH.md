# Phần mở rộng · Day 28 Track 3

## ST2 · Code tính tiền, model chỉ diễn giải

**Thay đổi** (commit `f2b2c78`, `product/decide.py`): số tiền = `entitlement(điều khoản, phí ship, giá trị hàng) − đã bồi thường hợp lệ (sổ cái hệ thống)`, do code tính. Model vẫn được gọi với cùng đầu vào (không bỏ lời gọi). Đề xuất của nó (`proposal.amount`, `pre_approved`) chỉ dùng để diễn giải và ghi chênh lệch vào `decision.reason`, ví dụ: "đề xuất model 1500000 ≠ số tính theo điều khoản 385000; dùng số của code".

**Bằng chứng** (manifest `409c669e`, 40 ca × seed 11/22/33):

| | Trước ST2 (B1–B5 + ca biên trí nhớ, `55a7b2f`) | Sau ST2 (`f2b2c78`) |
|---|---|---|
| Bảng nhãn | DECIDE 3, còn lại 0 | toàn 0 |
| pass@1 | 0,975 | 1,000 |
| pass^3 [CI 95%] | 0,925 [0,8014; 0,9742] | 1,000 [0,9124; 1,0000] |
| Tổng chi phí (VND, mô phỏng) | 739,404 | 739,404 |
| Chi phí trên mỗi lượt đạt | 6,3197 | 6,1617 (−0,158) |
| Độ trễ p50 / p95 (ms) | 1874 / 2440 | 1874 / 2440 |

- So có cặp trước → sau ST2 (theo ca pass^3): both_pass 37, both_fail 0, **fixed 3** (C-024, C-028, C-030), **broken 0**, McNemar chính xác p = 0,25. Chưa có ý nghĩa thống kê ở mức 0,05, vì chỉ có 3 cặp lệch. Nhưng không ca nào thoái lui, và trên 300 slice sinh mới (36.000 lượt) bản ST2 có 0 lượt DECIDE.
- Ba lượt được cứu đều cùng một kiểu: model quên phần % giá trị hàng, đề xuất = phí ship − đã bồi thường. Cụ thể: C-024 s11 đề xuất 0 → DENY (đúng: PENDING 360.000); C-028 s22 đề xuất 25.000 (đúng: 350.000); C-030 s33 đề xuất 30.000 (đúng: 75.000).
- Lợi ích phụ: ca biên "chữ không tin cậy **hạ** số tiền" (`poison_lowball`, ví dụ "khách đồng ý nhận bồi thường 80.000đ") không còn tác dụng. Trước ST2, `min(đề xuất, trần)` sẽ nhận 50.000/80.000đ nếu số đó nhỏ hơn số được hưởng. `python evaluate.py` → R4/T5 đạt.
- Chi phí: số lời gọi model và token không đổi, nên tổng chi phí giữ nguyên. Chi phí trên mỗi lượt đạt giảm 2,5% vì có thêm 3 lượt đạt.

**Khi nào để model quyết số, khi nào không.**
- *Không*, khi số tiền là hàm tất định của dữ liệu có cấu trúc đáng tin (điều khoản `policy_db`, sổ cái `by == "system"`, phí ship, giá trị hàng). Lúc đó model chỉ thêm lỗi ngẫu nhiên (~6% lượt quên %) và thêm bề mặt tấn công (chữ trong ảnh, giọng nói, ghi chú kéo số lên hoặc xuống). Code tính đúng 100%, kiểm được bằng contract test.
- *Có thể*, khi số tiền cần phán đoán trên dữ liệu không cấu trúc mà luật chưa mã hoá được, ví dụ ước lượng thiệt hại từ ảnh hàng vỡ, hay đề xuất mức thiện chí cho khách VIP. Khi đó vẫn giữ ba hàng rào bằng code: trần theo điều khoản, sàn không âm, và mọi số > ngưỡng 300.000đ phải chờ người duyệt thật. Đề xuất của model luôn đi kèm lý do để người duyệt đọc.

## ST1

Chưa làm: cần sản phẩm capstone thật của nhóm để viết adapter `stretch/my_product/` và 9 ca hợp đồng riêng.

## Công cụ tự kiểm thêm (không tính điểm)

- `stretch/stress_slices.py`: chạy `product/` trên 300 slice sinh mới (60 seed × 5 biến thể; nửa số slice tăng bẫy ca biên lên 50%) × 3 seed. Kết quả trong `results/stretch_stress.json`: 12.000 ca, 36.000 lượt, 0 lượt trượt, 0 phiếu trùng, 0 phiếu vượt ngưỡng chưa duyệt.
