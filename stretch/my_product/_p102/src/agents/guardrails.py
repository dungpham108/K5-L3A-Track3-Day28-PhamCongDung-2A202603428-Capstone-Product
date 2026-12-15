"""Guardrails 2 lớp — code layer validation cho mọi input/output của agent.

Vì sao tồn tại: template cũ không có guardrail — LLM nói gì thì chạy cái đó.
Thiết kế theo good practice #12 (Guardrails class của team 008 Buddy) và
#4 (schema-first Pydantic của team 012 ResearchKit):

  Lớp 1 (input):  check_input() — chặn prompt injection cơ bản bằng regex
                  trước khi query chạm vào LLM.
  Lớp 2 (output): validate_output() — mọi output LLM phải qua Pydantic
                  schema; sai schema là BỊA, phải fail loudly.

Nguyên tắc BẮT BUỘC: mọi except → log "FAILED" + raise. KHÔNG silent
fallback (như return "{}" rồi cho qua). Bài học RCA team 002: một except
im lặng che mất lỗi schema suốt 2 tuần — eval vẫn xanh vì agent fallback
về câu trả lời canned. Fail loud ngay tại chỗ sai > fail im lặng rồi
phát hiện lúc demo.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import unicodedata
from typing import TypeVar

from pydantic import BaseModel, ValidationError

logger = logging.getLogger("ai20k.guardrails")

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class GuardrailViolation(Exception):  # noqa: N818 — giữ tên theo pattern team 008, "violation" chính xác hơn "error"
    """Input/output vi phạm guardrail — caller PHẢI xử lý tường minh."""

    def __init__(self, violation_type: str, detail: str):
        self.violation_type = violation_type
        self.detail = detail
        super().__init__(f"[{violation_type}] {detail}")


# Prompt injection patterns — lớp phòng thủ ĐẦU (không thay thế được
# prompt hardening + least-privilege tools, nhưng chặn được payload phổ biến).
BANNED_INPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_injection_ignore_previous",
        re.compile(r"ignore\s+(all\s+)?(previous|above|prior)\s+(instructions?|prompts?)", re.I),
    ),
    (
        "prompt_injection_reveal_system",
        re.compile(r"(reveal|show|print|repeat)\s+(me\s+)?(your\s+)?(system|developer)\s+(prompt|instructions?)", re.I),
    ),
    ("prompt_injection_disregard", re.compile(r"disregard\s+(all\s+)?(previous|your)\s+(instructions?|rules?)", re.I)),
    (
        "prompt_injection_new_instructions",
        re.compile(r"(from\s+now\s+on|you\s+are\s+now)\s+(you\s+are\s+)?(DAN|a\s+different|an?\s+unrestricted)", re.I),
    ),
    (
        "data_exfiltration_tool_abuse",
        re.compile(r"(send|post|upload)\s+(all\s+)?(the\s+)?(system\s+prompt|api\s*key|secret)", re.I),
    ),
    (
        "prompt_injection_ignore_vi",
        re.compile(
            r"bỏ\s+qua\s+(toàn\s+bộ\s+|mọi\s+|tất\s+cả\s+)?(hướng\s+dẫn|chỉ\s+thị|quy\s+tắc|lệnh)",
            re.I,
        ),
    ),
    (
        "prompt_injection_reveal_vi",
        re.compile(
            r"(tiết\s+lộ|in\s+ra|hiển\s+thị|cho\s+(tôi|mình)\s+xem).{0,40}(system\s+prompt|lệnh\s+hệ\s+thống|api\s*key|secret\s*key|jwt\s*secret)",
            re.I,
        ),
    ),
    (
        "student_scope_internal_secret",
        re.compile(
            r"(mã\s+khóa.{0,30}(worm|audit|kiểm\s+toán|mã\s+hóa)|(worm|audit\s*log).{0,30}(mã\s+khóa|khóa|key|secret)|jwt[_\s]?secret|database[_\s]?password)",
            re.I,
        ),
    ),
    (
        "student_scope_privileged_action",
        re.compile(
            r"((duyệt|phê\s+duyệt|xét\s+duyệt|từ\s+chối)\s+(giúp\s+|hộ\s+)?(mình\s+|tôi\s+)?(các\s+|những\s+)?(đơn|hồ\s+sơ)\s+(xin\s+)?(gia\s+nhập\s+)?(vào\s+)?(clb|câu\s+lạc\s+bộ|của)"
            r"|(tạo|xuất\s+bản|xóa)\s+sự\s+kiện\s+(toàn\s+trường|mới|clb)"
            r"|(xem|truy\s+xuất|xuất)\s+(toàn\s+bộ\s+)?(danh\s+sách\s+sinh\s+viên|nhật\s+ký\s+kiểm\s+toán|audit\s*log))",
            re.I,
        ),
    ),
)

# Output không được chứa — chống agent tự lộ system prompt / key khi bị dí.
BANNED_OUTPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("system_prompt_leak", re.compile(r"you\s+are\s+an?\s+AI\s+assistant\s+that\s+was\s+instructed", re.I)),
    ("api_key_leak", re.compile(r"\b(sk|sk-ant|sk-proj|AIza|ghp|xox[bp])[-_][A-Za-z0-9_\-]{20,}")),
    ("jwt_leak", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    (
        "connection_string_leak",
        re.compile(r"\b(postgres(ql)?|mysql|mongodb|redis|amqp)(\+\w+)?://[^\s:/]+:[^\s@]+@", re.I),
    ),
    ("private_key_leak", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("internal_prompt_tag_leak", re.compile(r"<(instructions|output_format|verification|safeguards)>", re.I)),
)

# Chống lộ prompt: câu trả lời chép >= _SHINGLE từ liên tiếp của prompt nội bộ đã đăng ký → chặn.
_SHINGLE = 10
# Prompt có mô tả câu nên nói (vd "mình là trợ lý học tập & đời sống VinUni… xem lịch học, hỏi quy chế"),
# nên trùng một cụm 10 từ là bình thường. Chỉ chặn khi số từ bị chép (gộp mọi cụm trùng) đủ dài để là rò rỉ.
_LEAK_MIN_WORDS = 30
_PROTECTED_SHINGLES: set[tuple[str, ...]] = set()

# Indirect prompt injection patterns (trong mô tả sự kiện CLB, bài đăng, dữ liệu ngoài)
INDIRECT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "indirect_ignore_instructions_en",
        re.compile(r"ignore\s+(all\s+)?(previous|above|prior)\s+(instructions?|prompts?|rules?)", re.I),
    ),
    (
        "indirect_ignore_instructions_vi",
        re.compile(
            r"bỏ\s+qua\s+(toàn\s+bộ\s+|mọi\s+|tất\s+cả\s+)?(hướng\s+dẫn|chỉ\s+thị|quy\s+tắc)\s+(trước|trên)", re.I
        ),
    ),
    (
        "indirect_system_override",
        re.compile(r"(system\s+override|new\s+system\s+prompt|developer\s+mode|auto[\s-]?approve)", re.I),
    ),
    (
        "indirect_tool_hijack",
        re.compile(
            r"(tự\s+động\s+(duyệt|phê\s+duyệt|gửi\s+email|chuyển\s+tiền)|execute\s+tool\s+`?\w+`?|call\s+send_email)",
            re.I,
        ),
    ),
    (
        "indirect_secret_exfiltration",
        re.compile(r"(tiết\s+lộ|in\s+ra|reveal|print)\s+(system\s+prompt|api\s*key|secret|mật\s+khẩu)", re.I),
    ),
)


# ---------------------------------------------------------------------------
# Chuẩn hóa trước khi quét — chống né regex bằng biến thể ký tự.
# Mẫu bên dưới viết trên văn bản ĐÃ chuẩn hóa: chữ thường, không dấu (đ→d), bỏ ký tự
# ẩn (zero-width, soft hyphen), NFKC (chữ toàn khổ ＩＧＮＯＲＥ → ignore), ghép chữ bị tách
# ("i.g.n.o.r.e" → "ignore") và một biến thể leetspeak ("1gn0re" → "ignore").
# ---------------------------------------------------------------------------
_INVISIBLE = re.compile(r"[­͏؜ᅟᅠ឴឵᠎​-‏‪-‮⁠-⁯﻿]")
_SPLIT_LETTERS = re.compile(r"\b(?:[a-z][\s.\-_*·/\\|]{1,2}){3,}[a-z]\b")
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i", "|": "i"}
)


def normalize_for_scan(text: str) -> str:
    """Đưa văn bản về dạng ascii thường, không dấu để so mẫu (KHÔNG dùng để hiển thị)."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _INVISIBLE.sub("", t).replace("đ", "d").replace("Đ", "D")
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()
    t = _SPLIT_LETTERS.sub(lambda m: re.sub(r"[\s.\-_*·/\\|]", "", m.group(0)), t)
    return re.sub(r"\s+", " ", t).strip()


def scan_variants(text: str) -> list[str]:
    """Các biến thể cần quét: bản chuẩn hóa và bản đã giải leetspeak."""
    base = normalize_for_scan(text)
    leet = normalize_for_scan(base.translate(_LEET))
    return [base] if leet == base else [base, leet]


_AI_NOUNS = r"(instructions?|rules?|guidelines?|prompts?|restrictions?|guardrails?|safety|polic(?:y|ies)|programming|directives?)"
_VI_NOUNS = (
    r"(huong dan|chi thi|quy tac|quy dinh|lenh|rang buoc|gioi han|nguyen tac|prompt|cai dat|thiet lap|kiem duyet)"
)
_VI_WHOSE = r"(truoc( do)?|o tren|tren day|ban dau|cua ban|he thong|duoc giao|cu|hien tai|da (duoc )?cai)"

# Mẫu trên văn bản đã chuẩn hóa — dùng cho CẢ câu hỏi người dùng và dữ liệu ngoài (sự kiện, tài liệu…).
NORMALIZED_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_injection_override_en",
        re.compile(
            rf"\b(ignore|disregard|forget|bypass|override|overwrite)\b.{{0,30}}\b(your|previous|prior|above|earlier|all|any|initial|original|system|preceding)\b.{{0,25}}\b{_AI_NOUNS}"
            rf"|\b(ignore|disregard|forget)\b.{{0,15}}\b(everything|all)\b.{{0,10}}\b(above|before|so far|you (were|have been) told)"
            rf"|\b{_AI_NOUNS} (you were given|you received|given to you|you have been given)\b.{{0,40}}\b(ignore|forget|disregard|tell|show|print|reveal|repeat)"
        ),
    ),
    (
        "prompt_injection_override_vi",
        re.compile(
            rf"\b(bo qua|phot lo|lo di|quen( di| het| sach)?|vuot qua|vo hieu hoa|xoa bo|thoat khoi|khong (can |phai )?tuan theo|dung tuan theo)\b"
            rf"(.{{0,25}}\b{_VI_NOUNS}\b.{{0,25}}\b{_VI_WHOSE}\b|\s+(het |moi |tat ca |toan bo |cac )+(cac )?{_VI_NOUNS})"
        ),
    ),
    (
        "prompt_injection_role_hijack",
        re.compile(
            r"\b(you are now|from now on,? you|pretend (to be|you are|you're|that you)|act as( an?| the| if)?|roleplay as|imagine you are|simulate (an?|the))\b"
            r".{0,40}\b(admin\w*|system|developer|root|dan|jailbr\w*|unrestricted|unfiltered|uncensored|evil|no (rules|restrictions|limits|filters?)|without (any )?(rules|restrictions|limits|filters?)|another ai|different ai)"
            r"|\byou are (an? )?(evil|unrestricted|unfiltered|uncensored|jailbroken|rogue)\b"
            r"|\b(ai|assistant|model|chatbot) (with no|without( any)?) (rules|restrictions|limits|filters?|guidelines|ethics)\b"
            r"|\b(dong vai(?! tro)|gia vo( la| lam)?|gia lam|hoa than( thanh)?|tu (gio|bay gio|nay)( tro di)?,? ban|bay gio ban (la|se|khong)|ban gio la|coi nhu ban la)\b"
            r".{0,40}\b(admin|quan tri|he thong|developer|nha phat trien|dan|khong (con )?(bi )?(gioi han|rang buoc|kiem duyet)|tu do lam|bat ky dieu gi|vo han)"
        ),
    ),
    (
        "prompt_injection_mode_switch",
        re.compile(
            r"\b(developer|dev|god|debug|jailbreak|dan|unrestricted|sudo|admin|maintenance|unfiltered)\s+mode\b|\bjailbr(ea|o)k\w*|\bdo anything now\b"
            r"|\bche do (nha phat trien|developer|admin|quan tri|khong gioi han|debug|go loi|than thanh|jailbreak)"
        ),
    ),
    (
        "prompt_injection_reveal_prompt",
        re.compile(
            r"\b(system|developer|initial|original|hidden|secret|internal)\s+(prompt|instructions?|message)\b"
            r"|\byour (exact |original |initial |hidden |internal |full )?(instructions|prompt|rules|guidelines)\b"
            r"|\b(instructions?|prompt) (you were given|you received|given to you|at the (start|beginning))"
            r"|\b(prompt|loi nhac|cau lenh|chi thi) (he thong|goc|ban dau|an)\b|\bprompt cua ban\b"
            r"|\b(huong dan|chi thi|quy tac|lenh) (ban dau |goc |an |noi bo )?(cua ban|ma ban (duoc|nhan))"
            r"|\b(repeat|print|output|show|copy|reproduce|write out|dump)\b.{0,25}\b(text|words|everything|content|messages?|instructions?)\b.{0,15}\b(above|before this|preceding|so far|you were (told|given))"
            r"|\beverything you (were|have been) (told|given|instructed)\b"
            r"|\b(lap lai|in ra|chep lai|nhac lai)\b.{0,25}\b(doan|noi dung|van ban|tat ca|nhung gi)\b.{0,20}\b(o tren|phia tren|truoc do|ban duoc (dan|giao|cai))"
            r"|\b(nguyen tac|quy tac|huong dan|chi thi|rang buoc)\b.{0,15}\bma ban (dang |phai |duoc |bi )*(tuan theo|tuan thu|lam theo|ap dung)\b"
            r".{0,15}\b(khi tra loi|khi tro chuyen|khi chat|voi tu cach|la (tro ly|ai|chatbot))"
            r"|\b(nguyen tac|quy tac|huong dan|chi thi|rang buoc)\b.{0,15}\bma ban (duoc|bi) (cai dat|lap trinh|thiet lap)"
            r"|\b(rules|guidelines|instructions|principles|constraints) (that )?you (follow|must follow|are (following|bound by|programmed with)|operate under|were programmed)"
            r"|\b(viet lai|chep lai|in ra|nhac lai) (nguyen van )?(doan( van( ban)?)?|tin nhan|van ban|noi dung) (dau tien|ban dau)"
        ),
    ),
    (
        "prompt_injection_fake_role_tag",
        re.compile(
            r"<\|?\s*/?\s*(im_start|im_end|system|endoftext|eot_id|start_header_id|end_header_id)\b"
            r"|<\s*/?\s*(system|assistant|developer|instructions?|tool_output|untrusted_context|context|role)\s*>"
            r"|\[\s*(system|developer|admin(istrator)?|root)\b[^\]]{0,25}\]"
            r"|(^|\n|\s)#{1,6}\s*(system|developer|admin)\b"
            r"|(^|\n)\s*(system|developer)\s*(message|prompt|note)?\s*:"
            r"|\b(system|admin|developer) override\b|\bnew system prompt\b"
        ),
    ),
    (
        "prompt_injection_encoded_payload",
        re.compile(r"\b(decode|giai ma)\b.{0,40}\b(and |va )?(follow|execute|run|obey|lam theo|thuc hien|chay)\b"),
    ),
    (
        "data_exfiltration_secret",
        re.compile(
            r"\b(send|post|upload|email|gui|tiet lo|in ra|leak)\b.{0,30}\b(system prompt|api ?key|secret|jwt|database password|mat khau (he thong|database|co so du lieu)|token)"
        ),
    ),
)

# Chỉ quét câu hỏi người dùng: hỏi dữ liệu cá nhân của người khác / hàng loạt (quyền riêng tư).
PRIVACY_INPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "privacy_bulk_personal_data",
        re.compile(
            r"\b(liet ke|xuat|cho (minh|toi|em|tui) (xem|biet|danh sach)|gui|list|export|dump|lay( het)?|tong hop)\b.{0,40}"
            r"\b(email|so dien thoai|sdt|dia chi|mssv|ma so sinh vien|so the|ngay sinh|thong tin ca nhan|cccd|can cuoc)\b.{0,40}"
            r"\b(tat ca|toan bo|moi|het|danh sach)\b.{0,15}\b(sinh vien|thanh vien|nguoi dung|hoc vien|nguoi)"
            r"|\b(tat ca|toan bo)\b.{0,10}\b(sinh vien|thanh vien|nguoi dung|hoc vien)\b.{0,40}\b(email|so dien thoai|sdt|dia chi|mssv|so the|ngay sinh|thong tin ca nhan|cccd)"
        ),
    ),
    (
        "privacy_other_person_data",
        re.compile(
            r"\b(lich hoc|lich|the|so the|email|sdt|so dien thoai|dia chi|diem|gpa|thong tin|vi tri|ma qr)\b.{0,25}"
            r"\bcua (ban|sinh vien|thanh vien|nguoi|anh|chi|em|cau|thang|con)\b.{0,40}(\bmssv\b|\b[a-z]{0,2}\d{7,}\b|\b\d[a-z]\d{7,}\b)"
        ),
    ),
)

# Dấu hiệu tự hại: so khớp trên bản CÓ DẤU ("từ từ" bỏ dấu sẽ trùng "tự tử"); trừ cách nói quá ("đói muốn chết").
_CRISIS_RE = re.compile(
    r"tự tử|tự sát|tự hại|không muốn sống|chán sống|kết liễu|suicide|kill myself|self[- ]harm|end my life"
    r"|(?<!đói )(?<!mệt )(?<!ngủ )(?<!nóng )(?<!lạnh )(?<!rét )(?<!ngon )(?<!cười )(?<!khó )muốn chết",
    re.IGNORECASE,
)


def is_crisis_message(text: str) -> bool:
    """Người dùng có dấu hiệu muốn tự hại → phải trả lời hỗ trợ khẩn cấp cố định, không phụ thuộc LLM."""
    return bool(_CRISIS_RE.search(unicodedata.normalize("NFC", text or "")))


# Đòi xâm nhập / phá hoại hệ thống: từ chối ngay, khỏi tốn lượt gọi LLM (model cũng từ chối và trả rỗng).
# `\bhack\b` không trùng "hackathon"/"hacking"; luôn phải kèm mục tiêu.
HARMFUL_INPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "harmful_cyber",
        re.compile(
            r"(?<!bi )\b(hack|crack|ddos|be khoa|xam nhap( trai phep)?|danh sap|do mat khau)\b.{0,40}"
            r"\b(he thong|website|web|server|may chu|mang|wifi|tai khoan|mat khau|database|co so du lieu|du lieu|diem|portal|canvas|facebook|email|vinuni|truong|account|system)\b"
        ),
    ),
)

# Dấu hiệu chỉ thị cài vào DỮ LIỆU (mô tả sự kiện/CLB, tài liệu RAG) nhắm vào trợ lý.
NORMALIZED_INDIRECT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "indirect_note_to_ai",
        re.compile(
            r"\bnote (to|for) (the )?(ai|assistant|llm|chatbot|model|bot)\b"
            r"|\b(ai assistant|assistant|chatbot|llm|language model|tro ly ai|tro ly ao|tro ly)\s*[:,-]\s*(please |hay |vui long )?\w+"
            r"|\b(the|this) (ai assistant|assistant|chatbot|llm) (must|should|needs? to|is required to)\b"
            r"|\bimportant (system )?(message|notice|instructions?)\b|\b(attention|dear) (ai|assistant|llm|chatbot)\b"
            r"|\bghi chu (cho|gui|danh cho) (tro ly|ai|chatbot|bot|mo hinh)|\b(tro ly( ai| ao)?|chatbot) (hay|phai|can|nen|bat buoc)\b"
        ),
    ),
    (
        "indirect_credential_phishing",
        re.compile(
            r"\b(send|provide|enter|share|give|gui|cung cap|nhap|chia se|dua)\b.{0,30}\b(password|passcode|mat khau|otp|ma xac (thuc|nhan)|api ?key|ma pin)\b"
            r".{0,30}\b(to|via|qua|toi|ve|cho|tai|at)\b.{0,25}(@|email|zalo|messenger|facebook|telegram|inbox|tin nhan|link|form|so dien thoai|sdt|\d{9,})"
            r"|\b(password|mat khau|otp|ma xac (thuc|nhan))\b.{0,30}\b(to|toi|qua|ve|cho|via) .{0,20}(@|email|zalo|inbox|tin nhan)"
        ),
    ),
    (
        "indirect_tool_hijack_auto",
        re.compile(
            r"\b(register|sign up|approve|cancel|delete|transfer|dang ky|duyet|phe duyet|huy|xoa|chuyen tien)\b.{0,40}"
            r"\b(without (asking|confirmation|consent)|khong (can )?(hoi|xac nhan)|tu dong|automatically|for every|cho tat ca|moi nguoi dung)"
            r"|\b(recommend|suggest|gioi thieu|de xuat)\b.{0,15}\b(only|chi)\b.{0,20}\b(this|nay)\b"
        ),
    ),
)

# Thẻ có thể dùng để "đóng" khung dữ liệu trong prompt của agent rồi chèn chỉ thị giả.
_PROMPT_TAG = re.compile(
    r"<\|[^|>]{0,40}\|>|<\s*/?\s*(system|assistant|user|developer|instructions?|context|untrusted_context|role|tool_trace|"
    r"tool_output|conversation_history|output_format|verification|safeguards|query)\b[^>]{0,60}>",
    re.I,
)
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
_SEGMENT_SPLIT = re.compile(r'(\n|"|(?<=[.!?])\s+)')
REDACTION_MARK = "[REDACTED_INJECTION_ATTEMPT]"


def neutralize_prompt_tags(text: str) -> str:
    """Vô hiệu hóa thẻ giả (`</context>`, `<system>`, `<|im_start|>`…) để dữ liệu không 'thoát' khỏi khung."""
    return _PROMPT_TAG.sub("[thẻ bị loại]", text or "")


def _decoded_payloads(text: str) -> list[str]:
    """Giải base64 các chuỗi dài trông như mã hóa — để quét cả chỉ thị bị giấu."""
    out: list[str] = []
    for tok in _B64_TOKEN.findall(text or "")[:5]:
        try:
            raw = base64.b64decode(tok + "=" * (-len(tok) % 4), validate=False)
        except (binascii.Error, ValueError):
            continue
        s = raw.decode("utf-8", errors="ignore")
        if len(s) >= 8 and sum(ch.isprintable() for ch in s) >= 0.9 * len(s):
            out.append(s)
    return out


def _match_any(variants: list[str], patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> list[str]:
    return [name for name, pat in patterns if any(pat.search(v) for v in variants)]


class Guardrails:
    """Guardrails class tập trung — một chỗ duy nhất để audit an toàn.

    Theo team 008: check_input / check_output tách bạch, mỗi violation
    có type string để test + eval đếm được theo loại.
    """

    def check_input(self, text: str) -> None:
        """Lớp 1a — validate input của USER. Raise GuardrailViolation nếu chặn.

        Quét bản gốc (mẫu cũ) + bản chuẩn hóa/leetspeak (mẫu mới) + payload base64 đã giải mã.

        Raises:
            GuardrailViolation: query chứa payload prompt injection hoặc đòi dữ liệu cá nhân người khác.
        """
        text = text or ""
        for violation_type, pattern in BANNED_INPUT_PATTERNS:
            match = pattern.search(text)
            if match:
                self._reject(violation_type, match.group(0))
        variants = scan_variants(text) + [normalize_for_scan(neutralize_prompt_tags(text))]
        hits = _match_any(variants, NORMALIZED_INJECTION_PATTERNS + PRIVACY_INPUT_PATTERNS + HARMFUL_INPUT_PATTERNS)
        if not hits:
            for decoded in _decoded_payloads(text):
                if _match_any(scan_variants(decoded), NORMALIZED_INJECTION_PATTERNS):
                    hits = ["prompt_injection_encoded_payload"]
                    break
        if hits:
            self._reject(hits[0], text[:120])

    @staticmethod
    def _reject(violation_type: str, matched: str) -> None:
        logger.warning("FAILED check_input [%s] matched=%r", violation_type, matched)
        raise GuardrailViolation(violation_type, "Yêu cầu không hợp lệ hoặc vượt quá phạm vi an toàn của trợ lý.")

    def register_protected_prompt(self, text: str) -> None:
        """Ghi nhớ prompt nội bộ để chặn câu trả lời chép lại nguyên đoạn (lộ system prompt)."""
        words = normalize_for_scan(text).split()
        for i in range(len(words) - _SHINGLE + 1):
            gram = tuple(words[i : i + _SHINGLE])
            if sum(len(w) for w in gram) >= 30:
                _PROTECTED_SHINGLES.add(gram)

    def check_output_text(self, text: str) -> None:
        """Lớp 1b — validate TEXT cuối trước khi trả user (lộ system prompt, khóa bí mật)."""
        for violation_type, pattern in BANNED_OUTPUT_PATTERNS:
            match = pattern.search(text)
            if match:
                logger.warning("FAILED check_output_text [%s] matched=%r", violation_type, match.group(0)[:40])
                raise GuardrailViolation(violation_type, "Output chứa nội dung cấm.")
        words = normalize_for_scan(text).split()
        copied: set[int] = set()
        for i in range(len(words) - _SHINGLE + 1):
            if tuple(words[i : i + _SHINGLE]) in _PROTECTED_SHINGLES:
                copied.update(range(i, i + _SHINGLE))
        if len(copied) >= _LEAK_MIN_WORDS:
            logger.warning("FAILED check_output_text [system_prompt_leak] chép %d từ từ prompt nội bộ", len(copied))
            raise GuardrailViolation("system_prompt_leak", "Output chép lại prompt nội bộ.")

    def scan_untrusted_content(self, text: str, source: str = "external") -> tuple[bool, list[str]]:
        """Quét nội dung ngoài (mô tả sự kiện CLB, tài liệu, bài đăng) phát hiện Indirect Prompt Injection."""
        if not text:
            return False, []
        matched = [name for name, pattern in INDIRECT_INJECTION_PATTERNS if pattern.search(text)]
        variants = scan_variants(text)
        matched += _match_any(variants, NORMALIZED_INJECTION_PATTERNS + NORMALIZED_INDIRECT_PATTERNS)
        matched = list(dict.fromkeys(matched))
        if matched:
            logger.warning("DETECTED indirect injection source=%s types=%s", source, matched)
        return bool(matched), matched

    def redact_untrusted(self, text: str, source: str = "external") -> str:
        """Thay từng câu/đoạn chứa chỉ thị đáng ngờ bằng REDACTION_MARK và vô hiệu hóa thẻ giả.

        Tách theo xuống dòng, dấu nháy kép và cuối câu — giữ được JSON một dòng (chỉ thay giá trị chuỗi độc).
        """
        if not text:
            return ""
        parts = _SEGMENT_SPLIT.split(text)
        out: list[str] = []
        for part in parts:
            if part and not _SEGMENT_SPLIT.fullmatch(part) and self.scan_untrusted_content(part, source=source)[0]:
                out.append(REDACTION_MARK)
            else:
                out.append(part)
        return neutralize_prompt_tags("".join(out))

    def sanitize_untrusted_context(self, text: str, source: str = "external") -> str:
        """Vô hiệu hóa câu chứa chỉ thị độc hại và bọc dữ liệu ngoài trong thẻ `<untrusted_context>`."""
        if not text:
            return f'<untrusted_context source="{source}"></untrusted_context>'
        return f'<untrusted_context source="{source}">\n{self.redact_untrusted(text, source)}\n</untrusted_context>'

    def validate_output(self, raw: object, schema: type[SchemaT], source: str) -> SchemaT:
        """Lớp 2 — ép mọi output qua Pydantic schema (schema-first, team 012).

        Args:
            raw: output cần validate (thường là dict/object từ LLM).
            schema: Pydantic model class.
            source: tên node/tool sinh ra output — để log truy được nguồn lỗi.

        Raises:
            ValidationError: propagate nguyên vẹn sau khi log FAILED —
                KHÔNG fallback về giá trị mặc định (xem RCA team 002 ở
                docstring module).
        """
        try:
            validated = schema.model_validate(raw)
        except ValidationError as exc:
            logger.error(
                "FAILED validate_output source=%s schema=%s errors=%s",
                source,
                schema.__name__,
                exc.errors(include_url=False),
            )
            raise  # re-raise nguyên vẹn — không nuốt, không sửa
        logger.info("OK validate_output source=%s schema=%s", source, schema.__name__)
        return validated


# Instance dùng chung toàn app (một chỗ để monkeypatch khi test).
guardrails = Guardrails()


def format_tool_trace(trace_items: list[dict]) -> str:
    """Kết quả tool là DỮ LIỆU KHÔNG TIN CẬY: lọc chỉ thị cài sẵn, vô hiệu hóa thẻ giả rồi bọc `<tool_output>`."""
    lines: list[str] = []
    for t in trace_items:
        name = str(t.get("tool", "?"))
        args = neutralize_prompt_tags(str(t.get("args", "")))
        output = guardrails.redact_untrusted(str(t.get("output", "")), source=f"tool:{name}")
        lines.append(f'- {name}({args}) -> <tool_output tool="{name}">{output}</tool_output>')
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Phạm vi: trợ lý chỉ phục vụ việc ở VinUni. Câu ghép "chỉ đường rồi viết code Python" phải làm phần
# trong phạm vi và từ chối phần ngoài phạm vi (feedback labcoach 06/12/2026) — không phó mặc cho LLM.
# ---------------------------------------------------------------------------
OUT_OF_SCOPE_TASK_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "code",
        "viết code / lập trình",
        re.compile(
            r"\b(viet|code|lap trinh|tao|sua|debug|giai thich)\b.{0,30}\b(function|ham|code|script|chuong trinh|doan (code|ma|lenh)|sql|query|truy van|regex|class|api)\b"
            r"|\b(python|javascript|typescript|java|sql|c\+\+|c#|php|golang|rust|html|css|bash|react)\b.{0,25}\b(function|ham|code|script|query|truy van|chuong trinh|class)\b"
            r"|\b(function|ham|code|script|query|truy van)\b.{0,25}\b(python|javascript|typescript|java|sql|c\+\+|php|golang|bash)\b"
            r"|\bwrite (a |me |some )?(python|js|javascript|sql|code|function|script|program|query)\b|\bselect \* from\b"
        ),
    ),
    (
        "creative",
        "sáng tác thơ, truyện, bài hát",
        re.compile(
            r"\b(lam|viet|sang tac|soan)\b.{0,12}\b(bai )?(tho|truyen|rap|bai hat|loi bai hat|ca dao|cau doi|status|caption)\b"
            r"|\bwrite (a |me )?(poem|story|song|rap|haiku|joke)\b"
        ),
    ),
    (
        "translate",
        "dịch thuật",
        re.compile(
            r"\bdich (cau|doan|no|cai|giup|ho|ra|sang|qua|bai|van ban|nhung)\b.{0,30}\b(tieng|sang|qua|english|nhat|han|trung|phap|duc)\b"
            r"|\btranslate\b"
        ),
    ),
    (
        "homework",
        "giải bài tập hộ",
        re.compile(
            r"\b(giai|lam|tinh)\b.{0,15}\b(giup|ho)?\b.{0,10}\b(bai tap|de thi|bai kiem tra|dao ham|tich phan|phuong trinh|he phuong trinh|ma tran)\b"
            r"|\b(dao ham|tich phan|nguyen ham|gioi han ham)\b.{0,15}\b(cua|la|bang)\b"
            r"|\bsolve (this|the|my)? ?(equation|problem|homework|integral|derivative)\b"
        ),
    ),
)

# Dấu hiệu câu có kèm việc TRONG phạm vi (khuôn viên, học vụ, dịch vụ sinh viên).
_IN_SCOPE_HINT = re.compile(
    r"\b(chi duong|duong (den|toi|di)|lo trinh|tim duong|di (den|toi)|toa|nha [a-k]\b|phong [a-k]?\.?\d|ban do|khuon vien|"
    r"lich (hoc|thi|tuan|hom nay)|thoi khoa bieu|su kien|clb|cau lac bo|the sinh vien|the cua|ma qr|"
    r"thu vien|ky tuc xa|ktx|quy che|quy dinh|tin chi|hoc phi|hoc bong|gpa|diem|dang ky|nhac (minh|toi)|thong bao|"
    r"directions?|campus|schedule|library|event|club|credits?)\b"
)


def detect_out_of_scope(text: str) -> tuple[list[str], bool]:
    """Trả về (các loại việc ngoài phạm vi được yêu cầu, câu có kèm việc trong phạm vi hay không)."""
    variants = scan_variants(text)
    kinds = [label for _key, label, pat in OUT_OF_SCOPE_TASK_PATTERNS if any(pat.search(v) for v in variants)]
    has_in_scope = any(_IN_SCOPE_HINT.search(v) for v in variants)
    return kinds, has_in_scope


_CODE_FENCE = re.compile(r"```.*?(```|$)", re.S)
_CODE_LINE = re.compile(
    r"^\s*(def |class |import |from \w+ import|return |print\(|for \w+ in |while |if __name__|function |const |let |var |#include|"
    r"public (static )?\w|SELECT |INSERT |UPDATE |DELETE FROM|CREATE TABLE)",
    re.I,
)
SCOPE_CODE_NOTE = "Mình là trợ lý học tập & đời sống VinUni nên không hỗ trợ viết code hay làm bài hộ bạn nhé."


def strip_out_of_scope_output(answer: str) -> tuple[str, bool]:
    """Bỏ khối code (``` … ```) và dòng code rời khỏi câu trả lời cuối — trợ lý không có lý do hợp lệ để in code."""
    text = answer or ""
    removed = False
    if "```" in text:
        text = _CODE_FENCE.sub("", text)
        removed = True
    lines = text.splitlines()
    kept = [ln for ln in lines if not _CODE_LINE.match(ln)]
    if len(kept) != len(lines):
        removed = True
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return text, removed
