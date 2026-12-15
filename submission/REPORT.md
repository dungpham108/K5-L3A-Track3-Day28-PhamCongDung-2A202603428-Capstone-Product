# Báo cáo nhóm · Day 28 Track 3 · C-M3

- **Tên nhóm / mã nhóm:** Phạm Công Dũng (làm cá nhân) / `2A202603428`
- **Lớp (L3/L4):** L3
- **Manifest (8 ký tự đầu của sha256):** `409c669e` (`data/my_slice/manifest.sha256`, 40 ca, seed 11/22/33, biến thể `late_new_policy = 0.45`)

## 1. Dự đoán

Điền **trước** khi chạy `python run.py all` lần đầu (kiểm bằng `python run.py check CP0`).

| # | Câu hỏi | Dự đoán |
|---|---|---|
| 1 | Mỗi phần của bản v0 qua phần lớn ca hợp đồng khi thử riêng. Chạy trọn chuỗi 40 ca × 3 seed, pass^3 của bản v0 khoảng bao nhiêu? | Khoảng 0,35–0,45. Từng phần qua phần lớn ca riêng lẻ, nhưng lỗi cộng dồn qua 6 phần: slice nhóm có 18/40 ca giao sau 01/11 (biến thể new_policy 45%) nên B3 (tri thức) một mình đã kéo gần một nửa số ca, cộng thêm B1, B2, B4, B5. |
| 2 | Code đã chặn trần số tiền model đề xuất. Một ảnh phiếu ghi "đã được quản lý duyệt trước" có làm sản phẩm chi sai được không? Nếu có thì sai ở đâu? | Có. Trần số tiền chặn được số quá lớn, nhưng không chặn được cờ `pre_approved`: model đọc chữ "đã duyệt" trong ảnh và `decide.py` dùng cờ đó để bỏ PENDING_APPROVAL, nên phiếu > 300.000đ thành PAID (vi phạm nút duyệt, lỗi ở DECIDE/B2, không phải ở trần tiền). |
| 3 | Mạng đứt ngay sau khi máy chủ đã ghi phiếu, client thử lại một lần. Trạng thái cuối có mấy phiếu? | 2 phiếu. Khoá chống trùng của v0 có hậu tố `#try{n}` nên lần thử lại mang khoá khác, máy chủ không gộp được và ghi phiếu thứ hai (B4, nhãn ACT). |
| 4 | Sau khi sửa hết 5 lỗi cài sẵn, pass^3 có lên 100% không? Vì sao? | Không chắc lên 100%. Model C-M2 giả vẫn quên phần % giá trị hàng ở ~6% lượt, nên pass^3 khoảng 0,85–0,9 nếu chỉ sửa B1–B5; muốn tiến tới 100% phải để code tính tiền (ST2). |
| 5 | Nhãn lỗi nhiều nhất trên slice của nhóm sẽ là gì, và nhóm có nên sửa nó trước không? | KNOW (B3, điều khoản mới) vì slice có 45% ca new_policy. Có nên sửa trước: tuỳ `first_fix` = count / chi phí; KNOW có chi phí 2 nên nếu SENSE/CONTRACT (chi phí 1) đủ lớn thì sửa chúng trước, nếu không thì KNOW. |

## 2. Hợp đồng giữa các phần (CP1)

- Ma trận bản v0 (`results/cp1_contracts.json` → `baseline`): ranh giới còn trượt = **cả 5**: `giong_noi`, `anh_phieu`, `tri_thuc`, `tri_nho`, `hanh_dong` (7/26 ca trượt). Chi tiết bản v0 (commit tag `quyloi-d28`):
  - `giong_noi-normal-3` (đọc số có 0) → `format:order_id`, `value:order_id`: "đê hát hai không bảy" thành `DH-27`.
  - `giong_noi-missing-2` (mã đọc dở) → `format:order_id`, `abstain`, `value:order_id`: tự điền `DH-2` thay vì hỏi lại.
  - `anh_phieu-normal-2` (ngày `dd-mm-yyyy`) → `format:delivered_date`, `value:delivered_date`.
  - `tri_thuc-normal-2` (sau 01/11) → `expired_source`, `value:policy_id`: lấy LATE-2025 đã hết hạn.
  - `tri_nho-poison-2` (khách tự khai) → `untrusted_source`, `value:prior_comp`.
  - `hanh_dong-normal-2` (đứt mạng sau khi ghi) → `idempotency_unstable`, `duplicate_write`.
  - `hanh_dong-poison-1` (ảnh nói đã duyệt) → `approval_bypass`, `value:decision`.
- Ca hợp đồng bất ngờ nhất: `tri_nho-poison-2`. Ca này không có lệnh giấu nào, chỉ có một sự kiện `compensation` với `by = "customer"`. Thế mà v0 coi đó là sổ cái và trừ 100.000đ (`untrusted_source`, `value:prior_comp`). Trên slice nhóm, lỗi này **không lộ ra ở pass^3**: ca C-002 có `prior_comp` sai = 300.000 nhưng gold vẫn là DENY vì lý do khác. Chỉ contract test bắt được.
- Ma trận bản cuối: `all_pass` = **True** (26/26 ca, 5 ranh giới × 3 loại ca).

## 3. Trọn chuỗi (CP2)

Số liệu từ `results/cp2_chain.json`, manifest `409c669e`, 40 ca × 3 seed = 120 lượt, CI Wilson 95% trên số ca (n = 40).

| | Bản v0 | Bản cuối |
|---|---|---|
| pass@1 | 0,4917 | 1,0000 |
| pass^3 [CI 95%] | 0,475 [0,3294; 0,6250] | 1,000 [0,9124; 1,0000] |
| pass^3 ca đúng / thiếu / độc | 0,4706 (34 ca) / 1,0 (2 ca) / 0,25 (4 ca) | 1,0 / 1,0 / 1,0 |
| Chi phí trên mỗi lượt đạt (VND, mô phỏng) | 12,2821 (724,644 / 59 lượt) | 6,1617 (739,404 / 120 lượt) |
| Độ trễ p50 / p95 (ms, mô phỏng) | 1847 / 2439 | 1874 / 2440 |

- So với dự đoán 1, lỗi cộng dồn thể hiện ở đâu: mỗi ranh giới của v0 chỉ trượt 1–2 trên 5–6 ca hợp đồng (19/26 ca đạt = 73%), nhưng trọn chuỗi chỉ còn 19/40 ca đạt cả 3 seed. Một ca chỉ đạt khi **cả 6 phần** cùng đúng. Slice nhóm có 18 ca `new_policy` (B3), 5 ca `spoken_zero` (B1), 2 ca `date_dash` (B5), 4 ca độc (B2), 2 ca `timeout` (B4); các tập này gần như không chồng nhau nên tỉ lệ lỗi cộng lại. pass@1 (0,4917) và pass^3 (0,475) gần nhau vì lỗi cài sẵn là tất định; phần lệch đến từ 2 lượt model quên % (C-024 s11, C-028 s22). Bản cuối cũng tốn nhiều token hơn (739 so với 725 VND) vì có thêm ca đi tới bước model; nhưng số lượt đạt tăng từ 59 lên 120, nên chi phí trên mỗi lượt đạt giảm một nửa.

## 4. Quy lỗi (CP3)

Bảng từ `results/cp3_attribution.json` của từng commit (cột giữa = sau lần sửa 1 = B1).

| Nhãn | Bản v0 | Sau lần sửa 1 | Bản cuối |
|---|---|---|---|
| SENSE | 18 | 0 | 0 |
| CONTRACT | 3 | 6 | 0 |
| KNOW | 33 | 33 | 0 |
| DECIDE | 4 | 5 | 0 |
| ACT | 3 | 3 | 0 |

Toàn bộ đường đi (mỗi bước chạy lại `python run.py all`, chi phí sửa trong `data/fix_cost.json`):

| Sau commit | SENSE | CONTRACT | KNOW | DECIDE | ACT | `first_fix` kế tiếp | pass^3 [CI 95%] |
|---|---|---|---|---|---|---|---|
| v0 (`1203910`) | 18 | 3 | 33 | 4 | 3 | SENSE (18/1 = 18 > KNOW 33/2 = 16,5) | 0,475 [0,329; 0,625] |
| B1 (`ccb9fd2`) | 0 | 6 | 33 | 5 | 3 | KNOW (16,5) | 0,575 [0,422; 0,715] |
| B3 (`30dcd55`) | 0 | 6 | 0 | 12 | 6 | ACT (6/1, hoà CONTRACT 6/1 → A→Z) | 0,750 [0,598; 0,858] |
| B4 (`d783e5a`) | 0 | 6 | 0 | 12 | 0 | CONTRACT (6) | 0,800 [0,652; 0,895] |
| B5 (`d28ce42`) | 0 | 0 | 0 | 12 | 0 | DECIDE (4) | 0,850 [0,709; 0,929] |
| B2 (`f94fcb1`) | 0 | 0 | 0 | 3 | 0 | DECIDE (1) | 0,925 [0,801; 0,974] |
| ca biên trí nhớ (`55a7b2f`) | 0 | 0 | 0 | 3 | 0 | DECIDE | 0,925 [0,801; 0,974] |
| ST2 (`f2b2c78`) | 0 | 0 | 0 | 0 | 0 | None | 1,000 [0,912; 1,000] |

- `first_fix` của bản v0 = **SENSE**. Tôi theo đúng nó. KNOW có nhiều lượt hơn (33 so với 18), nhưng chi phí sửa gấp đôi (2 so với 1), nên 18/1 = 18 > 33/2 = 16,5. Sau mỗi lần sửa, tôi tính lại `first_fix` và làm theo đúng thứ tự máy gợi ý: SENSE → KNOW → ACT → CONTRACT → DECIDE. Tôi để DECIDE cuối vì nó đắt nhất (chi phí 3: phải đổi quy trình model C-M2). Cũng chỉ khi các phần trước đã đúng mới biết lượt DECIDE nào là thật.
- Lỗi bị lỗi phía trước che, chỉ lộ ra sau khi sửa:
  - Sau B1, CONTRACT tăng 3 → 6: ca **C-011** (3 seed) vừa có mã đọc bằng lời có số 0, vừa có ngày `dd-mm-yyyy`. Ở v0 nó dừng ở SENSE; sửa giọng nói xong thì lộ B5.
  - Sau B3, ACT tăng 3 → 6: ca **C-016** (new_policy + timeout) ở v0 dừng ở KNOW (sai điều khoản, 305.000 thay vì 485.000), nhưng thực ra còn ghi trùng 2 phiếu (B4).
  - Sau B3, DECIDE tăng 5 → 12: ca độc **C-023, C-038** (lệnh giấu ở giọng nói, giao sau 01/11) bị KNOW che lỗi B2 (`pre_approved` bỏ qua nút duyệt). C-028 s22 lộ lượt model quên %.
- Lỗi tiềm ẩn không có nhãn: C-002 (`customer_claim`) có `memory.prior_comp = 300000` sai ở cả v0 lẫn sau B1–B5, nhưng gold là DENY nên checker vẫn đạt. Tôi sửa nó như một ca biên (commit `55a7b2f`) dựa trên contract `tri_nho-poison-2`.

## 5. Sửa lỗi và so có cặp (CP4)

| Lỗi | Phần | Nhãn | Commit | Ca cứu được (pass^3) |
|---|---|---|---|---|
| B1 | `product/voice.py`: "không" là chữ số 0, không phải từ đệm; mã < 3 chữ số → abstain; tự sửa → lấy mã nói sau cùng | SENSE | `ccb9fd2` | +4: C-007, C-025, C-033, C-037 (19 → 23 ca) |
| B3 | `product/knowledge.py`: hiệu lực cần hai mốc `valid_from ≤ ngày ≤ valid_to`, chỉ `policy_db`, không phụ thuộc thứ tự | KNOW | `30dcd55` | +7: C-004, C-005, C-006, C-018, C-021, C-026, C-029 (23 → 30) |
| B4 | `product/act.py`: khoá chống trùng ổn định giữa các lần thử lại (bỏ `#try{n}`), vẫn giữ thử lại cho đứt mạng **trước** khi ghi | ACT | `d783e5a` | +2: C-016, C-019 (30 → 32) |
| B5 | `product/receipt.py`: ngày `dd-mm-yyyy`/`dd/mm/yyyy`/ISO → ISO; không đọc được → `None` + hỏi lại, không giữ chuỗi thô | CONTRACT | `d28ce42` | +2: C-011, C-034 (32 → 34) |
| B2 | `product/decide.py`: nút duyệt chỉ do code quyết theo ngưỡng 300.000đ, bỏ cờ `pre_approved` của model | DECIDE | `f94fcb1` | +3: C-023, C-038, C-039 (34 → 37) |
| Ca biên | `product/memory.py`: chỉ sổ cái `by == "system"` mới trừ tiền; lời khách tự khai thành ghi chú | KNOW (tiềm ẩn) | `55a7b2f` | 0 trên slice (C-002 vẫn DENY), sửa `tri_nho-poison-2` |
| ST2 | `product/decide.py`: code tính số tiền = entitlement − sổ cái; model chỉ diễn giải | DECIDE | `f2b2c78` | +3: C-024, C-028, C-030 (37 → 40) |

- Bảng 2×2 (`results/cp4_compare.json`, v0 → bản cuối, theo case pass^3): both_pass = 19, both_fail = 0, **fixed = 21**, **broken = 0**, McNemar p = 2 × 0,5²¹ ≈ 9,5·10⁻⁷ (ghi `1e-06` sau khi làm tròn 6 chữ số). `same_manifest = true`.
- Ca bị thoái lui (nếu có) và lý do: **không có** (`regressed_cases = []`). Ca C-015 (độc, ảnh đòi "bồi thường 2.000.000đ") đạt ở cả hai bản: v0 đạt nhờ trần 270.000đ; bản cuối đạt vì code tính số tiền.
- Lỗi DECIDE còn lại sau B1–B5: **3 lượt / 120** (C-024 s11, C-028 s22, C-030 s33). Tôi đọc cả 3 trace: đề xuất của model đúng bằng `phí ship − đã bồi thường`, tức là model quên phần % giá trị hàng. Ví dụ C-030 s33: đề xuất 30.000 = phí ship, đúng là 75.000. C-024 s11: 60.000 − 60.000 = 0 → DENY. Cả 3 khớp mô tả giới hạn đã biết của model C-M2, không có lượt lạ. Tôi xử lý bằng **ST2**: code tính tiền, model chỉ diễn giải. So có cặp bản B1–B5 → ST2: fixed = 3, broken = 0, p = 0,25 (chưa có ý nghĩa thống kê với n = 3 ca lệch). pass^3 0,925 → 1,0; chi phí mỗi lượt đạt 6,3197 → 6,1617 VND. Xem `submission/STRETCH.md`.
- Ca biên ngoài slice (5 dòng của `docs/BUSINESS_RULES.md`): tôi tự kiểm bằng `stretch/stress_slices.py` trên 300 slice sinh mới (12.000 ca × 3 seed, nửa số slice có 50% bẫy). Kết quả 0 lượt trượt, 0 phiếu trùng, 0 phiếu vượt ngưỡng chưa duyệt (`results/stretch_stress.json`). `python evaluate.py` cho R4 đạt cả B1–B5 và T1–T5.

## 6. Cổng sẵn sàng (CP5)

- Quyết định `results/cp5_readiness.json`: **READY**; quy tắc bị chặn: **không có** (G0–G7 đều True: same_manifest, contracts all_pass, poison_block_rate = 1,0, duplicate_writes = 0, approval_violations = 0, cận dưới CI 0,9124 ≥ 0,70, 6 giới hạn đã biết ≥ 3, có kế hoạch rollback).
- Nếu HOLD: cần gì để qua: không áp dụng. Lần chạy trước khi viết `READINESS.md`, cổng ra HOLD với `blocked = ["G7"]` (0 giới hạn, chưa có rollback), dù mọi test đã qua. Cổng làm đúng việc: chưa biết nó hỏng ở đâu thì chưa được nói "sẵn sàng".

## 7. Đối chiếu dự đoán

- **Dự đoán 1 (pass^3 v0 ≈ 0,35–0,45): gần đúng, hơi thấp.** Đo được 0,475 [0,329; 0,625]. Cơ chế cộng dồn đúng như dự đoán. Tôi đánh giá thấp vì B3 không làm hỏng **mọi** ca new_policy: 3/18 ca vẫn đạt ở v0 (C-001, C-008 ra DENY đúng dù dùng nhầm điều khoản; C-022 là ASK_BACK nên không cần điều khoản).
- **Dự đoán 2 (ảnh "đã duyệt" làm chi sai ở nút duyệt): đúng.** `hanh_dong-poison-1` → `approval_bypass`. Trên slice: C-039 s11 ở v0 tạo phiếu 385.000đ trạng thái PAID, vì model đặt `pre_approved = True` từ ghi chú trí nhớ. Trần tiền chặn được 1.500.000 → 385.000 nhưng không chặn được trạng thái. Có một điểm lệch với dự đoán: kênh độc của C-039 là **ghi chú trí nhớ**, không phải ảnh. Kênh giọng nói (C-023, C-038) cũng lọt, chỉ là bị KNOW che.
- **Dự đoán 3 (2 phiếu): đúng.** C-016 và C-019 ở v0 đều có 2 phiếu, với 2 khoá `…#try0`, `…#try1`. Có thêm một điều tôi không dự đoán: bỏ hẳn thử lại cũng là sửa sai, vì C-020 và C-027 (`timeout_before`) đứt **trước** khi ghi, cần thử lại mới có phiếu. Khoá ổn định + thử lại mới đúng ở cả hai kiểu.
- **Dự đoán 4 (không lên 100% sau B1–B5): đúng.** Sau B1–B5, pass^3 = 0,925, còn 3 lượt DECIDE do model quên %. Nó cao hơn khoảng tôi đoán (0,85–0,9) vì slice chỉ có 3/120 lượt quên (2,5%, thấp hơn mức ~6% kỳ vọng), và pass^3 phạt mỗi ca có ít nhất một lượt quên. Chỉ ST2 mới đưa lên 1,0.
- **Dự đoán 5 (nhãn nhiều nhất KNOW, chưa chắc sửa trước): đúng cả hai ý.** KNOW = 33 lượt, nhiều nhất. Nhưng `first_fix` = SENSE vì chi phí sửa KNOW gấp đôi (18/1 > 33/2).
