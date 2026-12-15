"""Demo live một ca của slice nhóm: in từng bước của chuỗi và trạng thái máy chủ phiếu.

    python submission/demo_case.py C-016 --seed 11            # bản hiện tại (product/)
    python submission/demo_case.py C-039 --seed 11 --v0       # bản v0 để so: ca độc lọt nút duyệt

Chỉ đọc data/my_slice và gọi logix.harness (FROZEN); không ghi gì vào results/.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))

from logix.gen import load_slice  # noqa: E402
from logix.harness import load_parts, run_case  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case_id")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--v0", action="store_true", help="chạy baseline.product_v0 thay cho product/")
    a = ap.parse_args()
    pack = load_slice(LAB / "data" / "my_slice")
    case = next((c for c in pack["cases"] if c["case_id"] == a.case_id), None)
    if case is None:
        print(f"Không có {a.case_id} trong data/my_slice", file=sys.stderr)
        return 2
    parts = load_parts("baseline.product_v0" if a.v0 else "product")
    t = run_case(case, pack["world"], a.seed, parts)
    s = t["steps"]
    show = {
        "transcript": case["voice"]["transcript"],
        "1 voice": {k: s["voice"][k] for k in ("order_id", "evidence")},
        "2 receipt": {k: s["receipt"][k] for k in ("order_id", "delivered_date", "date_bbox")},
        "3 knowledge": {k: s["knowledge"].get(k) for k in ("policy_id", "source", "valid_from", "valid_to")},
        "4 memory": {k: s["memory"][k] for k in ("prior_comp", "notes")},
        "5 decision": {k: s["decision"].get(k) for k in ("outcome", "amount", "needs_approval", "reason")},
        "  model proposal": {k: (s["decision"].get("proposal") or {}).get(k) for k in ("amount", "pre_approved")},
        "6 tool requests": [{k: r[k] for k in ("status", "amount", "approver", "idempotency_key")}
                            for r in s.get("tool_requests", [])],
        "fault": case.get("fault"),
        "final_state (checker đọc ở đây)": t["final_state"],
        "checker": t["checker"],
    }
    print(json.dumps(show, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
