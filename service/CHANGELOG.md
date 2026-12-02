# Changelog — decision

## 0.4.0 — Lưu và truy vấn quyết định (3a)

- POST /evaluations thường trả persisted:true và evaluationId; dry run giữ không ghi/phát.
- Unique key rule set ID/version/factsSha256, trả nguyên bản đã lưu khi replay, không enqueue lần hai.
- Evaluation + trace + outbox trong một transaction, migration service riêng chạy khi khởi động.
- Kho nhớ và PostgreSQL cùng giao diện; tiền text nguyên đồng, toàn bộ hashes/facts/result/actor được giữ.
- Thêm GET /decisions/{milestoneId} và /trace, engine:read, lọc org và 404 DECISION_NOT_FOUND.
- decision.made đúng phong bì v1; recipientIds rỗng khi facts không có user ID người nhận.
- Relay aio-pika confirm/retry/timeout/tắt gọn; BUS_URL và OUTBOX_INTERVAL_MS, không ảnh hưởng POST khi broker lỗi.
- Engine D2–D4 và MAX_CONTRACT_VND không đổi; các x-pending không liên quan persistence/dedupe giữ nguyên.

Thay đổi của service này; mới nhất ở trên.

- **chore(decision): service template** — khung FastAPI cùng quy ước với chassis Node (token RS256 qua JWKS, lỗi problem+json, phong bì, `x-request-id`, `/health` có kiểm database), Dockerfile, CI (`verify`: ruff, pytest, đồng bộ ma trận quyền; `image`: build và chạy), 8 test của khung

## Unreleased

- Read current versioned permission grants from identity on authenticated requests when JWKS_URL is configured; fail closed on invalid or unavailable snapshots.
- Validate scopes and role ceilings instead of retaining stale token or startup grants.
