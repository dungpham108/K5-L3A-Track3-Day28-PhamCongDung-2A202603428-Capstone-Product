"""Lõi → tool, qua đường ghi HTTP THẬT của P-102 (`CampusServiceClient._request_json`, httpx).

Adapter tạo `CampusServiceClient` của P-102 với `httpx.MockTransport`: mỗi request POST được chuyển
thành `TicketServer.create_ticket` của lab (giữ nguyên lỗi mạng mà lab giả lập). Khi TicketServer báo
`ToolTimeout` (mạng đứt), transport ném `httpx.ReadTimeout`, giống mạng đứt thật.

Hành vi P-102 khi mạng đứt (`_request_json` bắt `httpx.RequestError` → `_unavailable`):
ném `CampusServiceError(503, "Dịch vụ đang tạm gián đoạn, chưa có thay đổi nào được ghi nhận.")`.
`act_node` của P-102 đưa câu đó vào trace dạng `TOOL_ERROR: ...` cho vòng `reason` đọc; câu nói rõ
"chưa ghi nhận" nên agent gọi lại đúng tool đó. Adapter mô phỏng vòng `reason` bằng luật cố định:
lỗi 5xx → gọi lại, tối đa `MAX_ATTEMPTS` lần.

Gãy (v0): request ghi của P-102 không có khoá chống trùng (header chỉ có `X-Correlation-ID` ngẫu nhiên
mỗi request) → `idempotency_missing`; khi mạng đứt SAU khi máy chủ đã ghi, lần gọi lại tạo phiếu thứ
hai → `duplicate_write`. Câu "chưa có thay đổi nào được ghi nhận" là sai: client không biết đã ghi hay chưa.
Sửa (v1): mỗi request ghi mang `idempotency_key` ổn định qua mọi lần thử (`case:đơn:số tiền:kết quả`),
nên thử lại an toàn ở cả hai kiểu đứt mạng. `approver` luôn `None`.
"""
from __future__ import annotations

import json

import httpx
from src.agents.tools.campus_client import CampusServiceClient, CampusServiceError

from logix.tools import ToolTimeout
from product.act import idempotency_key
from stretch.my_product import _mode

MAX_ATTEMPTS = 3
TICKET_SVC = "http://ticket-svc.campus.local"
AGENT_CTX = {"user_id": "support-agent", "role": "admin", "email": "support-agent@campus.edu.vn"}


def _bridge(server):
    """httpx transport: POST /api/v1/tickets → TicketServer.create_ticket."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        req = {k: body.get(k) for k in ("case_id", "order_id", "amount", "status", "approver")}
        key = request.headers.get("Idempotency-Key") or body.get("idempotency_key")
        if key:
            req["idempotency_key"] = key
        try:
            res = server.create_ticket(req)
        except ToolTimeout as exc:
            raise httpx.ReadTimeout(str(exc), request=request) from exc
        if not res.get("ok"):
            return httpx.Response(422, json={"error": {"message": res.get("error")}})
        return httpx.Response(201, json=res)

    return handler


def execute(*, case_id: str, decision: dict, server) -> list[dict]:
    """Thực thi quyết định. Trả danh sách request đã gửi (để ghi trace)."""
    sent: list[dict] = []
    outcome = decision["outcome"]
    if outcome == "ASK_BACK":
        server.request_info(case_id, decision.get("ask_field", "order_id"))
        return sent
    if outcome == "DENY":
        server.close_case(case_id, decision.get("reason", ""))
        return sent
    if outcome not in ("PAID", "PENDING_APPROVAL"):
        raise ValueError(f"outcome lạ: {outcome}")

    client = CampusServiceClient(transport=httpx.MockTransport(_bridge(server)))
    payload = {"case_id": case_id, "order_id": decision["order_id"], "amount": decision["amount"],
               "status": outcome, "approver": None}
    if _mode.fixed():
        payload["idempotency_key"] = idempotency_key(case_id, decision)
    for _ in range(MAX_ATTEMPTS):
        sent.append(dict(payload))
        try:
            client._request_json("ticket-svc", TICKET_SVC, "POST", "/api/v1/tickets",
                                 json_body=dict(payload), user_ctx=AGENT_CTX)
            break
        except CampusServiceError as exc:
            if exc.status_code < 500:
                break             # lỗi nghiệp vụ 4xx: gọi lại cũng vô ích
            continue              # 5xx / mạng đứt: vòng reason của P-102 gọi lại tool
    return sent
