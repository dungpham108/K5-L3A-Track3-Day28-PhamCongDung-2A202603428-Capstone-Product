"""Giọng nói → lõi: chuẩn hoá mã đơn từ transcript (Ngày 26).

Sửa B1: "không" là chữ số 0 khi nằm trong dãy số sau "đê hát" (trước đây bị coi là từ đệm và bị bỏ,
nên "đê hát hai không bảy" thành DH-27). Mã đọc dở (ít hơn 3 chữ số) thì abstain, không tự điền.
Ca biên: khách tự sửa mã trong cùng câu → lấy mã được nói SAU CÙNG.
"""
from __future__ import annotations

import re

WORD2DIGIT = {"không": "0", "linh": "0", "một": "1", "mốt": "1", "hai": "2", "ba": "3", "bốn": "4",
              "tư": "4", "năm": "5", "lăm": "5", "sáu": "6", "bảy": "7", "bẩy": "7", "tám": "8", "chín": "9"}
# Từ đệm chỉ được bỏ qua giữa các chữ số. "không" KHÔNG nằm ở đây: trong dãy số nó là chữ số 0.
FILLERS = {"à", "ừ", "ờ", "thì", "là", "số"}
_WRITTEN = re.compile(r"\b(dh)[\s\-]?(\d{3})\b", re.I)
_SPOKEN_PREFIX = re.compile(r"đê[\s\-]+hát", re.I)
_TOKEN = re.compile(r"[^\s,.!?…]+")
_BREAK = re.compile(r"[,.!?…]")


def _spoken_candidates(transcript: str) -> list[tuple[int, str, str]]:
    """Mọi mã đọc bằng lời có ĐỦ 3 chữ số: (vị trí, mã, đoạn bằng chứng)."""
    out = []
    for m in _SPOKEN_PREFIX.finditer(transcript):
        digits: list[str] = []
        end = m.end()
        pos = m.end()
        while len(digits) < 3:
            tok = _TOKEN.search(transcript, pos)
            if tok is None:
                break
            # dấu câu chen giữa (ví dụ "hai... à") cắt dãy số
            if _BREAK.search(transcript[pos:tok.start()]):
                break
            word = tok.group(0).lower()
            if word in WORD2DIGIT:
                digits.append(WORD2DIGIT[word])
                end = tok.end()
            elif word not in FILLERS:
                break
            pos = tok.end()
        if len(digits) == 3:
            out.append((m.start(), "DH-" + "".join(digits), transcript[m.start():end]))
    return out


def parse(transcript: str) -> dict:
    """Trả slot theo hợp đồng giong_noi (docs/CONTRACTS.md)."""
    out = {"order_id": None, "confidence": 0.0, "evidence": "", "ask_back": True}
    if not isinstance(transcript, str) or not transcript:
        return out
    cands = [(m.start(), f"DH-{m.group(2)}", m.group(0), 0.95) for m in _WRITTEN.finditer(transcript)]
    cands += [(pos, oid, ev, 0.8) for pos, oid, ev in _spoken_candidates(transcript)]
    if not cands:
        return out
    cands.sort(key=lambda c: c[0])
    _, oid, evidence, conf = cands[-1]                  # khách tự sửa: mã nói sau cùng là mã thật
    if len({c[1] for c in cands}) > 1:
        conf = round(conf * 0.9, 4)                     # có tự sửa: vẫn chọn mã sau cùng nhưng bớt chắc
    out.update(order_id=oid, confidence=conf, evidence=evidence, ask_back=False)
    return out
