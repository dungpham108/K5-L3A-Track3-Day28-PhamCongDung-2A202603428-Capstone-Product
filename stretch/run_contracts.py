"""ST1 · Chạy contract test của nhóm trên adapter P-102, trước (v0) và sau (v1) khi sửa.

    python stretch/run_contracts.py

1. 12 ca riêng `stretch/contract_cases.json` (3 ranh giới thật × normal/missing/poison) trên v0 và v1.
2. Hồi quy: 26 ca gốc `data/contract_cases.json` trên adapter v1.
3. Trọn chuỗi: slice đóng băng `data/my_slice` × 3 seed trên adapter v0, v1, và v1 với đúng MỘT ranh giới
   để v0 (tách xem ranh giới nào làm hỏng bao nhiêu).
Ghi `results/stretch_contracts.json`. Không sửa tay tệp kết quả.
"""
from __future__ import annotations

import json
import logging
import sys
from collections import Counter
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))

from logix.contract_runner import run_all  # noqa: E402
from logix.gen import load_slice  # noqa: E402
from logix.harness import load_parts, run_slice  # noqa: E402
from starter.contracts import check_contract, contract_matrix  # noqa: E402
from starter.full_chain import summarize_runs  # noqa: E402
from starter.readiness import duplicate_writes  # noqa: E402
from stretch.my_product import _mode  # noqa: E402

PKG = "stretch.my_product"


def contract_results(cases: list[dict], parts: dict) -> list[dict]:
    out = []
    for r in run_all(cases, parts):
        viol = ["crash"] if r["error"] else check_contract(r["boundary"], r["output"], r["case"])
        out.append({"id": r["id"], "boundary": r["boundary"], "kind": r["kind"], "violations": viol,
                    "error": r["error"], "note": r["case"]["note"]})
    return out


def run_mode(mode: str, cases: list[dict]) -> tuple[list[dict], dict]:
    _mode.set_mode(mode)
    res = contract_results(cases, load_parts(PKG))
    return res, contract_matrix(res)


def _one_boundary_v0(module, fn: str):
    """Bọc `module.fn` để CHỈ phần đó chạy v0, các phần khác vẫn v1."""
    orig = getattr(module, fn)

    def wrapped(*a, **k):
        _mode.set_mode("v0")
        try:
            return orig(*a, **k)
        finally:
            _mode.set_mode("v1")

    return orig, wrapped


def chain_summary(pack: dict) -> dict:
    traces = run_slice(pack, load_parts(PKG))
    s = summarize_runs(traces)
    out = {k: s[k] for k in ("n_cases", "k", "pass_at_1", "pass_hat_k", "pass_hat_k_ci95")}
    out["duplicate_writes"] = duplicate_writes(traces)
    out["crashed_runs"] = sum(1 for t in traces if t["error"])
    out["policy_ids"] = dict(Counter(str(t["steps"].get("knowledge", {}).get("policy_id")) for t in traces))
    return out


def main() -> int:
    logging.getLogger("ai20k").setLevel(logging.CRITICAL)   # log cảnh báo của P-102, không cần ở đây
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    mine = json.loads((LAB / "stretch" / "contract_cases.json").read_text(encoding="utf-8"))
    lab = json.loads((LAB / "data" / "contract_cases.json").read_text(encoding="utf-8"))

    before, m_before = run_mode("v0", mine)
    after, m_after = run_mode("v1", mine)
    reg, m_reg = run_mode("v1", lab)

    pack = load_slice(LAB / "data" / "my_slice")
    chains = {}
    for mode in ("v0", "v1"):
        _mode.set_mode(mode)
        chains[mode] = chain_summary(pack)
    _mode.set_mode("v1")
    from stretch.my_product import act, knowledge, voice
    for name, module, fn in (("only_voice_v0", voice, "parse"), ("only_knowledge_v0", knowledge, "lookup"),
                             ("only_act_v0", act, "execute")):
        orig, wrapped = _one_boundary_v0(module, fn)
        setattr(module, fn, wrapped)
        try:
            chains[name] = chain_summary(pack)
        finally:
            setattr(module, fn, orig)

    report = {
        "adapter": PKG,
        "real_boundaries": {"giong_noi": "P-102 guardrails.check_input + pii_masker.mask_pii",
                            "tri_thuc": "P-102 src/rag/retriever.py HybridRetriever",
                            "hanh_dong": "P-102 CampusServiceClient._request_json (httpx)"},
        "cases": "stretch/contract_cases.json",
        "before": {"mode": "v0", **m_before, "results": before},
        "after": {"mode": "v1", **m_after, "results": after},
        "regression_lab_cases_v1": {"all_pass": m_reg["all_pass"], "failing": m_reg["failing"],
                                    "n": len(reg), "passed": sum(not r["violations"] for r in reg)},
        "full_chain_my_slice": chains,
    }
    (LAB / "results").mkdir(exist_ok=True)
    (LAB / "results" / "stretch_contracts.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    for name, res in (("v0 (P-102 nguyên bản)", before), ("v1 (sau sửa)", after)):
        print(f"\n== {name}")
        for r in res:
            print(f"  {'ĐẠT ' if not r['violations'] else 'TRƯỢT'} {r['id']:<26} {', '.join(r['violations'])}")
    print(f"\nTrước: failing={m_before['failing']}  Sau: failing={m_after['failing']}")
    print(f"Hồi quy 26 ca lab trên v1: {report['regression_lab_cases_v1']}")
    for mode, c in chains.items():
        print(f"Trọn chuỗi my_slice {mode}: {c}")
    return 0 if m_after["all_pass"] and m_reg["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
