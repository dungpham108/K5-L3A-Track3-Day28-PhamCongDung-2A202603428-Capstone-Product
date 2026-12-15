"""Thử product/ trên nhiều slice sinh mới (giống cách bộ chấm dùng slice ẩn H1–H3).

    python stretch/stress_slices.py            # 60 seed × 5 biến thể = 300 slice × 3 seed model

Nửa số slice tăng tỉ lệ bẫy ca biên lên 50% (khách tự khai, tự sửa mã, đúng ngày chuyển giao,
mạng đứt trước khi ghi, ghi chú hạ số tiền). Chỉ dùng để tự kiểm; product/ không đọc gold.
Ghi kết quả vào results/stretch_stress.json.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))

from logix.gen import VARIANTS, gen_slice  # noqa: E402
from logix.harness import load_parts, run_slice  # noqa: E402
from starter.attribution import tag_failure  # noqa: E402
from starter.readiness import approval_violations, duplicate_writes  # noqa: E402


def main() -> int:
    parts = load_parts("product")
    labels: Counter = Counter()
    tags: Counter = Counter()
    runs = cases = dup = appr = 0
    for s in range(60):
        for vi, v in enumerate(VARIANTS):
            v = dict(v)
            if s % 2:
                v["traps"] = 0.5
            pack = gen_slice(1000 + s * 7 + vi, variant=v, prefix="H")
            tr = run_slice(pack, parts)
            runs += len(tr)
            cases += len(pack["cases"])
            dup += duplicate_writes(tr)
            appr += approval_violations(tr)
            for c in pack["cases"]:
                tags.update(c["gold"]["tags"])
            labels.update(lab for lab in map(tag_failure, tr) if lab)
    out = {"slices": 300, "cases": cases, "runs": runs, "failed_runs_by_label": dict(labels),
           "duplicate_writes": dup, "approval_violations": appr, "tag_counts": dict(tags)}
    (LAB / "results").mkdir(exist_ok=True)
    (LAB / "results" / "stretch_stress.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                                         encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if not labels and not dup and not appr else 1


if __name__ == "__main__":
    sys.exit(main())
