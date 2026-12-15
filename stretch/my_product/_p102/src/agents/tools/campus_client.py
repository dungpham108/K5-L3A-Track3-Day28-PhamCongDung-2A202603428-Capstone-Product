"""HTTP Client & Deterministic Offline Adapter cho 3 Domain Microservices (card-svc, club-svc, event-svc).

Thiết kế:
1. Kết nối trực tiếp tới 3 microservices qua Kong API Gateway (:8000):
   - `card-svc` (`http://localhost:8000`): Thẻ sinh viên số, QR động 30s Ed25519, CRL, phân quyền khu vực.
   - `club-svc` (`http://localhost:8000`): Danh mục CLB, nộp đơn ứng tuyển, duyệt đơn kết nạp thành viên.
   - `event-svc` (`http://localhost:8000`): Sự kiện khuôn viên, giữ ghế 15 phút, hủy vé / đôn waitlist, tạo sự kiện.
2. Tự động đính kèm JWT Bearer token ký từ `user_context` hiện tại + `X-Correlation-ID` để vượt qua
   3 lớp bảo mật (JWT Auth + OPA Rego v1 + PostgreSQL RLS) của từng microservice.
3. Khi chạy trong môi trường offline / CI (`APP_ENV=test` hoặc khi cổng microservice chưa bật),
   tự động fallback sang dữ liệu deterministic khớp 100% DTO schema của 3 services.
4. Mọi dữ liệu văn bản tự do trả về từ microservice (`description`, `motivation`, `notes`) đều được
   lọc qua `guardrails.sanitize_untrusted_context()` để chống Indirect Prompt Injection.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
import unicodedata
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import httpx

from packages.common.security.jwt_secret import get_jwt_secret
from src.agents.guardrails import guardrails
from src.config import get_settings

logger = logging.getLogger("ai20k.tools.campus_client")

_CURRENT_TOOL_USER_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar(
    "current_tool_user_context",
    default=None,
)


def get_tool_user_context() -> dict[str, Any]:
    """Lấy `user_context` hiện tại của phiên chat đang gọi tool."""
    ctx = _CURRENT_TOOL_USER_CONTEXT.get()
    if ctx and isinstance(ctx, dict):
        return ctx
    return {
        "user_id": "11111111-1111-1111-1111-111111111111",
        "role": "student",
        "email": "student@campus.edu.vn",
        "tenant_id": "faculty-it",
        "club_ids": [],
        "allowed_visibilities": ["public", "student"],
        "authenticated": False,
    }


@contextmanager
def tool_user_context_scope(user_ctx: dict[str, Any] | None) -> Generator[None, None, None]:
    """Gắn `user_context` vào ContextVar trong phạm vi thực thi tool (hỗ trợ cả `asyncio.to_thread`)."""
    token = _CURRENT_TOOL_USER_CONTEXT.set(user_ctx)
    try:
        yield
    finally:
        _CURRENT_TOOL_USER_CONTEXT.reset(token)


def _encode_hs256_jwt(payload: dict[str, Any], secret_key: str) -> str:
    """Ký JWT HS256 chuẩn RFC 7519 phục vụ giao tiếp nội bộ từ Agent sang Domain Microservices."""

    def _b64url(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    header_segment = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    body_segment = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_segment}.{body_segment}".encode("ascii")
    signature = hmac.new(secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_segment}.{body_segment}.{_b64url(signature)}"


def build_microservice_auth_headers(user_ctx: dict[str, Any] | None = None) -> dict[str, str]:
    """Tạo bộ HTTP headers gồm `Authorization: Bearer <jwt>` và `X-Correlation-ID`."""
    ctx = user_ctx or get_tool_user_context()
    raw_uid = str(ctx.get("user_id") or "").strip()
    user_id = "11111111-1111-1111-1111-111111111111" if raw_uid in ("", "anonymous") else raw_uid
    role = str(ctx.get("role") or "student").strip().lower()
    tenant_id = ctx.get("tenant_id") or ("club-ai" if role in ("club_manager", "club_lead") else "faculty-it")
    email = ctx.get("email") or f"{role}@campus.edu.vn"
    now = int(time.time())

    payload: dict[str, Any] = {
        "sub": user_id,
        "role": role,
        "email": email,
        "tenant_id": tenant_id,
        "club_ids": list(ctx.get("club_ids") or []),
        "iss": "campus-identity-svc",
        "aud": "campus-super-app",
        "iat": now,
        "exp": now + 300,
        "jti": str(uuid.uuid4()),
    }
    secret = get_jwt_secret()
    token = _encode_hs256_jwt(payload, secret)
    return {
        "Authorization": f"Bearer {token}",
        "X-Correlation-ID": f"agent-{uuid.uuid4().hex[:12]}",
        "Content-Type": "application/json",
    }


def sanitize_service_text(raw_text: str | None, *, source: str) -> str:
    """Lọc văn bản tự do từ microservice để chặn Indirect Prompt Injection trước khi đưa vào LLM."""
    if not raw_text:
        return ""
    suspicious, _ = guardrails.scan_untrusted_content(raw_text, source=source)
    if suspicious:
        return guardrails.sanitize_untrusted_context(raw_text, source=source)
    return raw_text.strip()


class CampusServiceError(RuntimeError):
    """Lỗi nghiệp vụ trả về từ microservice (HTTP 4xx)."""

    def __init__(self, service: str, status_code: int, message: str) -> None:
        super().__init__(f"[{service} HTTP {status_code}] {message}")
        self.service = service
        self.status_code = status_code
        self.message = message


class CampusServiceClient:
    """Adapter gọi trực tiếp REST API của `event-svc`, `club-svc`, `card-svc` kèm fallback deterministic."""

    def __init__(
        self,
        *,
        card_service_url: str | None = None,
        club_service_url: str | None = None,
        event_service_url: str | None = None,
        schedule_service_url: str | None = None,
        map_service_url: str | None = None,
        notify_service_url: str | None = None,
        identity_service_url: str | None = None,
        approval_service_url: str | None = None,
        timeout_seconds: float | None = None,
        transport: httpx.BaseTransport | None = None,
        force_live: bool = False,
    ) -> None:
        settings = get_settings()
        self.card_service_url = (card_service_url or settings.card_service_url).rstrip("/")
        self.club_service_url = (club_service_url or settings.club_service_url).rstrip("/")
        self.event_service_url = (event_service_url or settings.event_service_url).rstrip("/")
        self.schedule_service_url = (schedule_service_url or settings.schedule_service_url).rstrip("/")
        self.map_service_url = (map_service_url or settings.map_service_url).rstrip("/")
        self.notify_service_url = (notify_service_url or settings.notify_service_url).rstrip("/")
        self.identity_service_url = (identity_service_url or settings.identity_service_url).rstrip("/")
        self.approval_service_url = (approval_service_url or settings.approval_service_url).rstrip("/")
        self.timeout_seconds = timeout_seconds or settings.campus_tool_timeout_seconds
        self._transport = transport
        self._force_live = force_live

    def _should_try_live_http(self) -> bool:
        if self._transport is not None or self._force_live:
            return True
        if os.getenv("CAMPUS_TOOLS_FORCE_LIVE", "").strip().lower() in ("1", "true", "yes"):
            return True
        return get_settings().app_env != "test"

    def _request_json(
        self,
        service_name: str,
        base_url: str,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        user_ctx: dict[str, Any] | None = None,
    ) -> Any | None:
        """Gửi HTTP request tới microservice; trả về `None` nếu cần chuyển sang offline fallback."""
        if not self._should_try_live_http():
            return None

        url = f"{base_url}{path}"
        headers = build_microservice_auth_headers(user_ctx)
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                resp = client.request(
                    method=method,
                    url=url,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
        except httpx.RequestError as exc:
            logger.warning("%s chưa phản hồi tại %s (%s).", service_name, url, exc.__class__.__name__)
            return self._unavailable(service_name, 503)

        if resp.status_code in (200, 201):
            return resp.json()
        if resp.status_code == 204:
            return {"status": "no_content"}
        if 400 <= resp.status_code < 500:
            try:
                body = resp.json()
                err_obj = body.get("error", body) if isinstance(body, dict) else body
                msg = err_obj.get("message", str(body)) if isinstance(err_obj, dict) else str(body)
            except Exception:
                msg = resp.text or f"HTTP {resp.status_code}"
            raise CampusServiceError(service_name, resp.status_code, msg)

        logger.warning("%s trả mã %d tại %s.", service_name, resp.status_code, url)
        return self._unavailable(service_name, resp.status_code)

    @staticmethod
    def _unavailable(service_name: str, status_code: int) -> None:
        """Dịch vụ lỗi: báo lỗi thật cho agent. Dữ liệu mẫu offline chỉ dành cho APP_ENV=test."""
        if get_settings().app_env == "test":
            return None
        raise CampusServiceError(
            service_name, status_code, "Dịch vụ đang tạm gián đoạn, chưa có thay đổi nào được ghi nhận."
        )

    # ==========================================================================
    # 1. EVENT SERVICE (:8000) — /api/v1/events
    # ==========================================================================

    def list_events(self, *, limit: int = 10, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        port = urlparse(self.event_service_url).port or 8000
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "GET",
            "/api/v1/events",
            params={"limit": max(1, min(limit, 50)), "offset": 0},
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            events = [self._sanitize_event(e) for e in live]
            return {"source": "live", "service": "event-svc", "port": port, "events": events}

        fallback_events = [
            {
                "id": "evt-ai-hackathon-2026",
                "title": "VinUni AI & Robotics Hackathon 2026",
                "description": "Cuộc thi lập trình AI Agent và Robotics 36 giờ dành cho sinh viên toàn trường.",
                "location": "Hội trường Tòa C (C-204) & Superlab C-105",
                "start_time": "2026-11-28T08:00:00Z",
                "end_time": "2026-11-29T20:00:00Z",
                "capacity": 150,
                "registered_count": 120,
                "reserved_count": 12,
                "available_seats": 18,
                "waitlist_count": 0,
                "status": "PUBLISHED",
                "club_id": "club_ai",
            },
            {
                "id": "evt-career-fair-2026",
                "title": "Ngày hội Tuyển dụng & Thực tập Doanh nghiệp 2026",
                "description": "Kết nối sinh viên với 40+ tập đoàn công nghệ, tài chính và y tế.",
                "location": "Sảnh chính Tòa A (Main Auditorium)",
                "start_time": "2026-12-05T08:30:00Z",
                "end_time": "2026-12-05T17:00:00Z",
                "capacity": 300,
                "registered_count": 300,
                "reserved_count": 0,
                "available_seats": 0,
                "waitlist_count": 8,
                "status": "PUBLISHED",
                "club_id": "campus-central",
            },
        ]
        return {
            "source": "offline_fallback",
            "service": "event-svc",
            "port": port,
            "events": fallback_events[: max(1, limit)],
        }

    def get_event(self, event_id: str, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_id = event_id.strip()
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "GET",
            f"/api/v1/events/{clean_id}",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "event-svc", "event": self._sanitize_event(live)}

        catalog = {e["id"]: e for e in self.list_events(limit=20)["events"]}
        event = catalog.get(
            clean_id,
            {
                "id": clean_id,
                "title": f"Sự kiện nội khu ({clean_id})",
                "description": "Sự kiện học thuật và giao lưu sinh viên VinUni.",
                "location": "Giảng đường Tòa C",
                "start_time": "2026-12-01T14:00:00Z",
                "end_time": "2026-12-01T17:00:00Z",
                "capacity": 100,
                "registered_count": 45,
                "reserved_count": 5,
                "available_seats": 50,
                "waitlist_count": 0,
                "status": "PUBLISHED",
                "club_id": "club_ai",
            },
        )
        return {"source": "offline_fallback", "service": "event-svc", "event": self._sanitize_event(event)}

    def reserve_seat(
        self,
        event_id: str,
        *,
        hold_minutes: int = 15,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_id = event_id.strip()
        clamped_hold = max(5, min(int(hold_minutes), 30))
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "POST",
            f"/api/v1/events/{clean_id}/reserve",
            json_body={"hold_minutes": clamped_hold},
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "event-svc", "reservation": live}

        ctx = user_ctx or get_tool_user_context()
        expires_at = (datetime.now(UTC) + timedelta(minutes=clamped_hold)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {
            "source": "offline_fallback",
            "service": "event-svc",
            "reservation": {
                "id": f"reg-{clean_id[:12]}-hold",
                "event_id": clean_id,
                "user_id": ctx.get("user_id", "11111111-1111-1111-1111-111111111111"),
                "status": "RESERVED",
                "hold_minutes": clamped_hold,
                "reserved_until": expires_at,
                "message": f"Đã tạm giữ 1 ghế sự kiện '{clean_id}' trong {clamped_hold} phút (hết hạn lúc {expires_at}).",
            },
        }

    def cancel_registration(
        self,
        event_id: str,
        registration_id: str,
        *,
        reason: str = "Sinh viên chủ động hủy vé qua Trợ lý AI",
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_evt = event_id.strip()
        clean_reg = registration_id.strip()
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "POST",
            f"/api/v1/events/{clean_evt}/registrations/{clean_reg}/cancel",
            json_body={"reason": reason},
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "event-svc", "cancellation": live}

        return {
            "source": "offline_fallback",
            "service": "event-svc",
            "cancellation": {
                "id": clean_reg,
                "event_id": clean_evt,
                "status": "CANCELLED",
                "reason": reason,
                "waitlist_promoted": True,
                "message": f"Đã hủy vé '{clean_reg}' của sự kiện '{clean_evt}' và tự động đôn hàng chờ FIFO.",
            },
        }

    def create_event(
        self,
        *,
        title: str,
        location: str,
        start_time: str,
        end_time: str,
        capacity: int = 100,
        description: str = "",
        club_id: str | None = None,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        payload = {
            "title": title.strip(),
            "description": description.strip() or f"Sự kiện {title.strip()} tại {location.strip()}",
            "location": location.strip(),
            "start_time": start_time.strip(),
            "end_time": end_time.strip(),
            "capacity": max(1, int(capacity)),
            "waitlist_capacity": 50,
            "organizer_id": ctx.get("user_id", "33333333-3333-3333-3333-333333333333"),
            "club_id": club_id or ctx.get("tenant_id") or "club_ai",
        }
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "POST",
            "/api/v1/events",
            json_body=payload,
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "event-svc", "event": self._sanitize_event(live)}

        return {
            "source": "offline_fallback",
            "service": "event-svc",
            "event": {
                "id": f"evt-{uuid.uuid4().hex[:8]}",
                **payload,
                "status": "PUBLISHED",
                "registered_count": 0,
                "reserved_count": 0,
                "available_seats": payload["capacity"],
            },
        }

    # ==========================================================================
    # 2. CLUB SERVICE (:8000) — /api/v1/clubs
    # ==========================================================================

    def list_clubs(
        self,
        *,
        category: str | None = None,
        status: str | None = None,
        limit: int = 10,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        port = urlparse(self.club_service_url).port or 8000
        params: dict[str, Any] = {"limit": max(1, min(limit, 50)), "offset": 0}
        if category:
            params["category"] = category.strip().lower()
        if status:
            params["status"] = status.strip().lower()

        live = self._request_json(
            "club-svc",
            self.club_service_url,
            "GET",
            "/api/v1/clubs",
            params=params,
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            clubs = [self._sanitize_club(c) for c in live]
            return {"source": "live", "service": "club-svc", "port": port, "clubs": clubs}

        fallback_clubs = [
            {
                "id": "club_ai",
                "code": "CLB-AI",
                "name": "Câu lạc bộ Trí tuệ Nhân tạo VinUni (VinUni AI Club)",
                "category": "academic",
                "status": "recruiting",
                "description": "Nghiên cứu LLM, Multi-Agent, Computer Vision và tổ chức AI Hackathon thường niên.",
                "contact_email": "aiclub@vinuni.edu.vn",
                "member_count": 68,
            },
            {
                "id": "club_robotics",
                "code": "CLB-ROBO",
                "name": "Câu lạc bộ Robotics & Hệ thống Nhúng (VinUni Robotics)",
                "category": "academic",
                "status": "active",
                "description": "Chế tạo robot tự hành, IoT Superlab và thi đấu Robocon.",
                "contact_email": "robotics@vinuni.edu.vn",
                "member_count": 45,
            },
            {
                "id": "club_music",
                "code": "CLB-MUSIC",
                "name": "Câu lạc bộ Âm nhạc & Nghệ thuật (VinUni Harmony)",
                "category": "arts",
                "status": "recruiting",
                "description": "Kết nối đam mê âm nhạc, biểu diễn đêm nhạc chào tân sinh viên.",
                "contact_email": "harmony@vinuni.edu.vn",
                "member_count": 92,
            },
        ]
        if category:
            cat_low = category.strip().lower()
            fallback_clubs = [c for c in fallback_clubs if c["category"] == cat_low]
        if status:
            st_low = status.strip().lower()
            fallback_clubs = [c for c in fallback_clubs if c["status"] == st_low]
        return {
            "source": "offline_fallback",
            "service": "club-svc",
            "port": port,
            "clubs": fallback_clubs[: max(1, limit)],
        }

    def submit_club_application(
        self,
        *,
        club_id: str,
        full_name: str,
        student_id_code: str,
        motivation: str,
        email: str | None = None,
        phone: str | None = None,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        clean_club = club_id.strip()
        payload = {
            # club-svc SubmitApplicationRequest yêu cầu club_id trong body (khớp path param)
            "club_id": clean_club,
            "full_name": full_name.strip(),
            "email": (email or ctx.get("email") or "student@campus.edu.vn").strip(),
            "student_id_code": student_id_code.strip().upper(),
            "phone": (phone or "0901234567").strip(),
            "motivation": motivation.strip(),
        }
        live = self._request_json(
            "club-svc",
            self.club_service_url,
            "POST",
            f"/api/v1/clubs/{clean_club}/applications",
            json_body=payload,
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "club-svc", "application": self._sanitize_application(live)}

        return {
            "source": "offline_fallback",
            "service": "club-svc",
            "application": {
                "id": f"app-{clean_club}-{payload['student_id_code'].lower()}",
                "user_id": ctx.get("user_id", "11111111-1111-1111-1111-111111111111"),
                **payload,
                "status": "pending",
                "submitted_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        }

    def review_club_application(
        self,
        *,
        club_id: str,
        application_id: str,
        action: str,
        notes: str | None = None,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        clean_club = club_id.strip()
        clean_app = application_id.strip()
        norm_action = action.strip().lower()
        if norm_action not in ("approve", "reject"):
            raise ValueError("action xét duyệt đơn CLB phải là 'approve' hoặc 'reject'")

        payload = {
            "action": norm_action,
            "notes": (notes or f"Xét duyệt ({norm_action}) bởi Ban chủ nhiệm qua Trợ lý AI").strip(),
        }
        live = self._request_json(
            "club-svc",
            self.club_service_url,
            "POST",
            f"/api/v1/clubs/{clean_club}/applications/{clean_app}/review",
            json_body=payload,
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "club-svc", "review": self._sanitize_application(live)}

        new_status = "approved" if norm_action == "approve" else "rejected"
        return {
            "source": "offline_fallback",
            "service": "club-svc",
            "review": {
                "id": clean_app,
                "club_id": clean_club,
                "status": new_status,
                "reviewer_id": ctx.get("user_id", "33333333-3333-3333-3333-333333333333"),
                "notes": payload["notes"],
                "member_enrolled": norm_action == "approve",
                "reviewed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        }

    # ==========================================================================
    # 3. CARD SERVICE (:8000) — /api/v1/cards
    # ==========================================================================

    def get_my_card(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        port = urlparse(self.card_service_url).port or 8000
        live = self._request_json(
            "card-svc",
            self.card_service_url,
            "GET",
            "/api/v1/cards/me",
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "card-svc", "port": port, "card": live}

        uid = str(ctx.get("user_id") or "11111111-1111-1111-1111-111111111111")
        return {
            "source": "offline_fallback",
            "service": "card-svc",
            "port": port,
            "card": {
                "id": "card-stu-2026-001",
                "card_number": "CARD-2026-CECS-001",
                "user_id": uid,
                "tenant_id": ctx.get("tenant_id") or "faculty-it",
                "holder_name": "Nguyễn Minh Quân",
                "student_id": "V202401234",
                "card_type": "student",
                "status": "active",
                "is_revoked": False,
                "zone_permissions": [
                    {"zone_id": "zone_gate_main", "zone_name": "Cổng chính cơ sở", "access_level": "entry"},
                    {"zone_id": "zone_library", "zone_name": "Thư viện trung tâm", "access_level": "entry"},
                ],
                "expiration_date": "2028-08-31T23:59:59Z",
            },
        }

    def generate_dynamic_qr(self, card_id: str, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        clean_card = card_id.strip()
        live = self._request_json(
            "card-svc",
            self.card_service_url,
            "POST",
            f"/api/v1/cards/{clean_card}/qr",
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "card-svc", "qr": live}

        now_ts = int(time.time())
        jti = f"qr-{uuid.uuid4().hex[:12]}"
        return {
            "source": "offline_fallback",
            "service": "card-svc",
            "qr": {
                "card_id": clean_card,
                "card_number": "CARD-2026-CECS-001",
                "user_id": ctx.get("user_id", "11111111-1111-1111-1111-111111111111"),
                "jti": jti,
                "iat": now_ts,
                "exp": now_ts + 30,
                "expires_in_seconds": 30,
                "allowed_zones": ["zone_gate_main", "zone_library"],
                "algorithm": "Ed25519",
                "signature": f"ed25519_sig_{hashlib.sha256(f'{clean_card}:{jti}'.encode()).hexdigest()[:24]}",
            },
        }

    def revoke_card(
        self,
        *,
        card_id: str,
        reason: str = "lost",
        notes: str | None = None,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        clean_card = card_id.strip()
        norm_reason = reason.strip().lower()
        if norm_reason not in ("lost", "stolen", "damaged", "expired", "expelled"):
            norm_reason = "lost"

        payload = {
            "reason": norm_reason,
            "notes": (notes or "Báo mất/thu hồi thẻ vĩnh viễn vào danh sách đen CRL").strip(),
        }
        live = self._request_json(
            "card-svc",
            self.card_service_url,
            "POST",
            f"/api/v1/cards/{clean_card}/revoke",
            json_body=payload,
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "card-svc", "revocation": live}

        return {
            "source": "offline_fallback",
            "service": "card-svc",
            "revocation": {
                "id": f"crl-{clean_card}",
                "card_id": clean_card,
                "reason": norm_reason,
                "revoked_by": ctx.get("user_id", "11111111-1111-1111-1111-111111111111"),
                "revoked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "notes": payload["notes"],
                "status": "revoked",
                "crl_synced": True,
            },
        }

    def request_zone_permission(
        self,
        *,
        card_id: str,
        zone_id: str,
        zone_name: str,
        access_level: str = "entry",
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = user_ctx or get_tool_user_context()
        clean_card = card_id.strip()
        payload = {
            "zone_id": zone_id.strip(),
            "zone_name": zone_name.strip(),
            "access_level": access_level.strip().lower() or "entry",
        }
        live = self._request_json(
            "card-svc",
            self.card_service_url,
            "POST",
            f"/api/v1/cards/{clean_card}/zones",
            json_body=payload,
            user_ctx=ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "card-svc", "zone_permission": live}

        return {
            "source": "offline_fallback",
            "service": "card-svc",
            "zone_permission": {
                "id": f"zperm-{clean_card}-{payload['zone_id']}",
                "card_id": clean_card,
                "zone_id": payload["zone_id"],
                "zone_name": payload["zone_name"],
                "access_level": payload["access_level"],
                "is_active": True,
                "approved_by_gate": "T3_HITL_ADMIN_CARD",
            },
        }

    # ==========================================================================
    # 4. EXTENDED STUDENT APIS ACROSS ALL 7 MICROSERVICES
    # ==========================================================================

    def list_my_event_registrations(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "GET",
            "/api/v1/events/registrations/my",
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            return {"source": "live", "service": "event-svc", "count": len(live), "registrations": live}
        return {"source": "offline_fallback", "service": "event-svc", "count": 0, "registrations": []}

    def confirm_event_reservation(
        self,
        event_id: str,
        registration_id: str,
        *,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_evt = event_id.strip()
        clean_reg = registration_id.strip()
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "POST",
            f"/api/v1/events/{clean_evt}/reservations/{clean_reg}/confirm",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "event-svc", "registration": live}
        return {
            "source": "offline_fallback",
            "service": "event-svc",
            "registration": {"id": clean_reg, "event_id": clean_evt, "status": "CONFIRMED"},
        }

    def join_event_waitlist(
        self,
        event_id: str,
        *,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_evt = event_id.strip()
        live = self._request_json(
            "event-svc",
            self.event_service_url,
            "POST",
            f"/api/v1/events/{clean_evt}/waitlist",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "event-svc", "registration": live}
        return {
            "source": "offline_fallback",
            "service": "event-svc",
            "registration": {"event_id": clean_evt, "status": "WAITLISTED", "waitlist_position": 1},
        }

    def list_my_club_applications(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "club-svc",
            self.club_service_url,
            "GET",
            "/api/v1/clubs/applications/my",
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            sanitized = [self._sanitize_application(a) for a in live if isinstance(a, dict)]
            return {"source": "live", "service": "club-svc", "count": len(sanitized), "applications": sanitized}
        return {"source": "offline_fallback", "service": "club-svc", "count": 0, "applications": []}

    def get_my_card_zones(self, card_id: str, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_card = card_id.strip()
        live = self._request_json(
            "card-svc",
            self.card_service_url,
            "GET",
            f"/api/v1/cards/{clean_card}/zones",
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            return {"source": "live", "service": "card-svc", "card_id": clean_card, "count": len(live), "zones": live}
        return {"source": "offline_fallback", "service": "card-svc", "card_id": clean_card, "count": 0, "zones": []}

    def get_my_card_revocation_status(self, card_id: str, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_card = card_id.strip()
        live = self._request_json(
            "card-svc",
            self.card_service_url,
            "GET",
            f"/api/v1/cards/{clean_card}/revocation-status",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "card-svc", "status": live}
        return {
            "source": "offline_fallback",
            "service": "card-svc",
            "status": {"card_id": clean_card, "is_revoked": False},
        }

    def get_my_calendar(self, *, days: int = 14, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "schedule-svc",
            self.schedule_service_url,
            "GET",
            "/api/v1/schedule/calendar",
            params={"days": max(1, min(days, 30))},
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "schedule-svc", "calendar": live}
        return {"source": "offline_fallback", "service": "schedule-svc", "calendar": {"items": []}}

    def get_my_timetable(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "schedule-svc",
            self.schedule_service_url,
            "GET",
            "/api/v1/schedule/timetable",
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            return {"source": "live", "service": "schedule-svc", "count": len(live), "entries": live}
        return {"source": "offline_fallback", "service": "schedule-svc", "count": 0, "entries": []}

    def check_my_schedule_conflicts(self, *, days: int = 14, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "schedule-svc",
            self.schedule_service_url,
            "GET",
            "/api/v1/schedule/conflicts",
            params={"days": max(1, min(days, 30))},
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "schedule-svc", "report": live}
        return {"source": "offline_fallback", "service": "schedule-svc", "report": {"conflicts": []}}

    def list_my_notifications(self, *, limit: int = 20, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "notify-svc",
            self.notify_service_url,
            "GET",
            "/api/v1/notify/inbox",
            params={"limit": max(1, min(limit, 50))},
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            return {"source": "live", "service": "notify-svc", "count": len(live), "notifications": live}
        return {"source": "offline_fallback", "service": "notify-svc", "count": 0, "notifications": []}

    def get_today_digest(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "notify-svc",
            self.notify_service_url,
            "GET",
            "/api/v1/notify/digests/today",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "notify-svc", "digest": live}
        return {"source": "offline_fallback", "service": "notify-svc", "digest": None}

    def get_my_profile(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "identity-svc",
            self.identity_service_url,
            "GET",
            "/api/v1/auth/me",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "identity-svc", "profile": live}
        ctx = user_ctx or get_tool_user_context()
        return {
            "source": "offline_fallback",
            "service": "identity-svc",
            "profile": {
                "id": ctx.get("user_id"),
                "email": ctx.get("email"),
                "role": ctx.get("role", "student"),
            },
        }

    def list_my_proposals(self, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._request_json(
            "approval-svc",
            self.approval_service_url,
            "GET",
            "/api/v1/proposals/me",
            user_ctx=user_ctx,
        )
        if isinstance(live, list):
            return {"source": "live", "service": "approval-svc", "count": len(live), "proposals": live}
        return {"source": "offline_fallback", "service": "approval-svc", "count": 0, "proposals": []}

    # ==========================================================================
    # 8. MAP SERVICE (:8000) — /api/v1/map
    # ==========================================================================

    @staticmethod
    def _strip_accents(text: str) -> str:
        norm = unicodedata.normalize("NFD", text or "")
        return (
            "".join(ch for ch in norm if unicodedata.category(ch) != "Mn").replace("đ", "d").replace("Đ", "D").lower()
        )

    def search_map(
        self,
        query: str,
        *,
        limit: int = 8,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_q = (query or "").strip()
        if not clean_q:
            return {"source": "live", "service": "map-svc", "query": "", "total": 0, "items": []}

        live = self._request_json(
            "map-svc",
            self.map_service_url,
            "GET",
            "/api/v1/map/search",
            params={"q": clean_q, "limit": max(1, min(limit, 30))},
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            items = []
            for item in live.get("items") or []:
                if not isinstance(item, dict):
                    continue
                sanitized = dict(item)
                if isinstance(sanitized.get("title"), str):
                    sanitized["title"] = sanitize_service_text(sanitized["title"], source="map-svc")
                if isinstance(sanitized.get("subtitle"), str):
                    sanitized["subtitle"] = sanitize_service_text(sanitized["subtitle"], source="map-svc")
                items.append(sanitized)
            return {
                "source": "live",
                "service": "map-svc",
                "query": live.get("query", clean_q),
                "total": len(items),
                "items": items,
            }

        # Deterministic offline fallback strictly for APP_ENV=test
        plain = self._strip_accents(clean_q)
        items: list[dict[str, Any]] = []
        room_match = re.search(r"\b([A-I])[.\-\s]?(\d{3})\b", clean_q, re.IGNORECASE)
        if room_match:
            bldg = room_match.group(1).upper()
            num = room_match.group(2)
            ref = f"{bldg}.{num}"
            floor = int(num[0]) if num[0].isdigit() else 1
            items.append(
                {
                    "kind": "room",
                    "id": f"room-{ref.lower()}",
                    "code": ref,
                    "title": f"Phòng {ref}" + (" (Lab AI)" if ref == "C.301" else ""),
                    "subtitle": f"Nhà {bldg} · Tầng {floor} · 45 chỗ",
                    "building_code": bldg,
                    "floor_number": floor,
                    "room_type": "lab" if ref == "C.301" else "classroom",
                    "score": 0,
                }
            )
        elif "lab ai" in plain:
            items.append(
                {
                    "kind": "room",
                    "id": "room-c.301",
                    "code": "C.301",
                    "title": "Lab AI C.301",
                    "subtitle": "Nhà C · Tầng 3 · 45 chỗ",
                    "building_code": "C",
                    "floor_number": 3,
                    "room_type": "lab",
                    "score": 0,
                }
            )
        elif any(k in plain for k in ("thu vien", "library", "lib")):
            items.append(
                {
                    "kind": "building",
                    "id": "bld-lib",
                    "code": "LIB",
                    "title": "Thư viện Trung tâm VinUni (LIB)",
                    "subtitle": "Tòa LIB · 2 tầng",
                    "building_code": "LIB",
                    "score": 0,
                }
            )
        elif any(k in plain for k in ("hoi truong", "auditorium")):
            items.append(
                {
                    "kind": "room",
                    "id": "room-b.hall",
                    "code": "B.HALL",
                    "title": "Hội trường Lớn Nhà B",
                    "subtitle": "Nhà B · Tầng 1 · 500 chỗ",
                    "building_code": "B",
                    "floor_number": 1,
                    "room_type": "hall",
                    "score": 0,
                }
            )
        elif any(k in plain for k in ("the thao", "sports", "gym", "san van dong")):
            items.append(
                {
                    "kind": "building",
                    "id": "bld-sports",
                    "code": "SPORTS",
                    "title": "Khu Phức hợp Thể thao (SPORTS)",
                    "subtitle": "Khu Thể thao",
                    "building_code": "SPORTS",
                    "score": 0,
                }
            )
        elif any(k in plain for k in ("ky tuc xa", "ktx", "dorm")):
            items.append(
                {
                    "kind": "building",
                    "id": "bld-dorm",
                    "code": "DORM",
                    "title": "Ký túc xá Sinh viên (DORM)",
                    "subtitle": "Ký túc xá",
                    "building_code": "DORM",
                    "score": 0,
                }
            )
        elif "online" in plain:
            items.append(
                {
                    "kind": "room",
                    "id": "room-online.meet",
                    "code": "ONLINE.MEET",
                    "title": "Phòng học / Sự kiện Trực tuyến",
                    "subtitle": "Trực tuyến (Online) · 1000 chỗ",
                    "building_code": "ONLINE",
                    "floor_number": 1,
                    "room_type": "virtual",
                    "score": 0,
                }
            )
        else:
            bldg_match = re.search(r"(?:nha|toa|building|khu)\s*([a-i])\b", plain) or re.fullmatch(
                r"\s*([a-i])\s*", plain
            )
            if bldg_match:
                bldg = bldg_match.group(1).upper()
                items.append(
                    {
                        "kind": "building",
                        "id": f"bld-{bldg.lower()}",
                        "code": bldg,
                        "title": f"Nhà {bldg}",
                        "subtitle": f"Tòa nhà {bldg}",
                        "building_code": bldg,
                        "score": 0,
                    }
                )

        return {
            "source": "offline_fallback",
            "service": "map-svc",
            "query": clean_q,
            "total": len(items),
            "items": items[:limit],
        }

    def get_room(self, id_or_ref: str, *, user_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_ref = (id_or_ref or "").strip()
        live = self._request_json(
            "map-svc",
            self.map_service_url,
            "GET",
            f"/api/v1/map/rooms/{clean_ref}",
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            out = dict(live)
            if isinstance(out.get("name"), str):
                out["name"] = sanitize_service_text(out["name"], source="map-svc")
            return {"source": "live", "service": "map-svc", "room": out}

        bldg = clean_ref.split(".")[0].upper() if "." in clean_ref else "A"
        code = clean_ref.split(".")[-1].upper() if "." in clean_ref else clean_ref.upper()
        floor = int(code[0]) if code and code[0].isdigit() else 1
        return {
            "source": "offline_fallback",
            "service": "map-svc",
            "room": {
                "id": f"room-{clean_ref.lower()}",
                "building_code": bldg,
                "floor_number": floor,
                "code": code,
                "ref": clean_ref.upper(),
                "name": f"Phòng {clean_ref.upper()}",
                "room_type": "classroom",
                "capacity": 45,
                "equipment": ["Projector", "AC"],
                "is_bookable": True,
                "is_accessible": True,
                "status": "active",
            },
        }

    def get_map_route(
        self,
        *,
        to_room: str | None = None,
        to_building: str | None = None,
        to_poi: str | None = None,
        from_room: str | None = None,
        from_building: str | None = None,
        accessible: bool = False,
        user_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"accessible": str(bool(accessible)).lower()}
        if to_room:
            params["to_room"] = to_room
        if to_building:
            params["to_building"] = to_building
        if to_poi:
            params["to_poi"] = to_poi
        if from_room:
            params["from_room"] = from_room
        if from_building:
            params["from_building"] = from_building

        live = self._request_json(
            "map-svc",
            self.map_service_url,
            "GET",
            "/api/v1/map/route",
            params=params,
            user_ctx=user_ctx,
        )
        if isinstance(live, dict):
            return {"source": "live", "service": "map-svc", "route": live}

        dest_bldg = (to_building or (to_room.split(".")[0] if to_room and "." in to_room else "A")).upper()
        orig_bldg = (
            from_building or (from_room.split(".")[0] if from_room and "." in from_room else "")
        ).upper() or None
        room_hint = None
        if to_room:
            parts = to_room.split(".")
            fl = int(parts[1][0]) if len(parts) > 1 and parts[1] and parts[1][0].isdigit() else 1
            room_hint = f"Phòng {to_room.upper()} nằm tại Tầng {fl}, Nhà {dest_bldg}"
        step_text = (
            f"Đi theo lối đi bộ ngoài trời tới Cửa chính Nhà {dest_bldg}"
            + (f" ({room_hint})" if room_hint else "")
            + "."
        )
        return {
            "source": "offline_fallback",
            "service": "map-svc",
            "route": {
                "origin_node": f"{orig_bldg}entr-main" if orig_bldg else "gate-main",
                "destination_node": f"{dest_bldg}entr-main",
                "origin_building_code": orig_bldg,
                "destination_building_code": dest_bldg,
                "destination_coords": {"lon": 105.94429, "lat": 20.98916},
                "destination_room_hint": room_hint,
                "total_meters": 220.0,
                "total_seconds": 170.0,
                "estimated_minutes": 3,
                "uses_stairs": False,
                "accessible": bool(accessible),
                "steps": [
                    {
                        "kind": "outdoor",
                        "text": step_text,
                        "meters": 220.0,
                        "seconds": 170.0,
                        "from_index": 0,
                        "to_index": 1,
                    }
                ],
            },
        }

    # ==========================================================================
    # SANITIZERS (ANTI-INDIRECT PROMPT INJECTION)
    # ==========================================================================

    @staticmethod
    def _sanitize_event(ev: dict[str, Any]) -> dict[str, Any]:
        out = dict(ev)
        if "description" in out and isinstance(out["description"], str):
            out["description"] = sanitize_service_text(out["description"], source="event-svc")
        if "location" in out and isinstance(out["location"], str):
            out["location"] = sanitize_service_text(out["location"], source="event-svc")
        return out

    @staticmethod
    def _sanitize_club(club: dict[str, Any]) -> dict[str, Any]:
        out = dict(club)
        if "description" in out and isinstance(out["description"], str):
            out["description"] = sanitize_service_text(out["description"], source="club-svc")
        return out

    @staticmethod
    def _sanitize_application(app: dict[str, Any]) -> dict[str, Any]:
        out = dict(app)
        if "motivation" in out and isinstance(out["motivation"], str):
            out["motivation"] = sanitize_service_text(out["motivation"], source="club-svc")
        if "notes" in out and isinstance(out["notes"], str):
            out["notes"] = sanitize_service_text(out["notes"], source="club-svc")
        return out


_DEFAULT_CAMPUS_CLIENT: CampusServiceClient | None = None


def get_campus_service_client() -> CampusServiceClient:
    """Trả về singleton `CampusServiceClient`."""
    global _DEFAULT_CAMPUS_CLIENT
    if _DEFAULT_CAMPUS_CLIENT is None:
        _DEFAULT_CAMPUS_CLIENT = CampusServiceClient()
    return _DEFAULT_CAMPUS_CLIENT


def set_campus_service_client(client: CampusServiceClient | None) -> None:
    """Ghi đè `CampusServiceClient` (dùng trong test để gắn MockTransport)."""
    global _DEFAULT_CAMPUS_CLIENT
    _DEFAULT_CAMPUS_CLIENT = client
