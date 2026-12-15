"""CP4 · So có cặp trước và sau khi sửa, trên CÙNG manifest (Video L3, N20, N23)."""
from __future__ import annotations

import math
from math import comb


def paired_table(before: dict[str, bool], after: dict[str, bool]) -> dict[str, int]:
    """Bảng 2×2 theo case (pass^k). Chỉ xét case có ở cả hai bên.

    Khoá: both_pass, both_fail, fixed (trượt -> đạt), broken (đạt -> trượt).
    """
    t = {"both_pass": 0, "both_fail": 0, "fixed": 0, "broken": 0}
    for c in before:
        if c not in after:
            continue
        b, a = bool(before[c]), bool(after[c])
        if b and a:
            t["both_pass"] += 1
        elif not b and not a:
            t["both_fail"] += 1
        elif a:
            t["fixed"] += 1
        else:
            t["broken"] += 1
    return t


def mcnemar_exact_p(fixed: int, broken: int) -> float:
    """p-value hai phía của kiểm định McNemar chính xác (nhị thức, p = 0,5). Không có cặp lệch -> 1.0."""
    n = fixed + broken
    if n == 0:
        return 1.0
    k = min(fixed, broken)
    tail = sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def same_manifest(sha_before: str, sha_after: str, frozen_sha: str) -> bool:
    """Luật "không dời cột gôn": cả hai lần chạy dùng đúng manifest đã đóng băng."""
    b, a, f = (str(x or "").strip().lower() for x in (sha_before, sha_after, frozen_sha))
    return bool(f) and b == f and a == f


def _delta(after: float, before: float):
    d = after - before
    if math.isnan(d):
        return None
    return round(d, 4) if math.isfinite(d) else d


def compare_runs(before: dict, after: dict, sha_before: str, sha_after: str, frozen_sha: str) -> dict:
    """before/after: kết quả summarize_runs. Trả bảng so sánh cho results/cp4_compare.json."""
    cb, ca = before["case_pass_hat_k"], after["case_pass_hat_k"]
    paired = paired_table(cb, ca)
    return {
        "same_manifest": same_manifest(sha_before, sha_after, frozen_sha),
        "paired": paired,
        "mcnemar_p": round(mcnemar_exact_p(paired["fixed"], paired["broken"]), 6),
        "delta_pass_hat_k": _delta(after["pass_hat_k"], before["pass_hat_k"]),
        "delta_cost_per_solved_vnd": _delta(after["cost_per_solved_vnd"], before["cost_per_solved_vnd"]),
        "regressed_cases": sorted(c for c in cb if c in ca and cb[c] and not ca[c]),
    }
