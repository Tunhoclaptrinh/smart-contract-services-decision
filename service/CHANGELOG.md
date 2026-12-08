# Changelog — decision

## 2026-12-08

- Evaluate administrator-defined milestone types with the eight rules shared by every scope of their pinned release, only when the type is unknown and the supplied scope matches the contract package convention.
- Preserve existing type/scope validation, release hashes, original rules and golden engine results; reject ambiguous common rules.


## Phase 2.13 — Execution internal evaluations

- Thêm route nội bộ nhận facts và notification.members, xác thực bằng EXECUTION_DECISION_KEY qua x-execution-key.
- Ghi actor service:execution trong tổ chức bên mua; chọn userId BUYER được phân công đúng sequence cho decision.made.
- Replay giữ người nhận của event đầu tiên; API công khai và schema facts giữ nguyên.

## Phase 2.12 — Decision event hashes

- Đưa factsSha256 và decisionSha256 từ evaluation đã lưu vào decision.made.data trong cùng transactional outbox.
- Schema event v1 kiểm định dạng SHA-256 khi có hai trường này; không bắt buộc chúng với event v1 cũ.
- Kiểm tra hai hash trong event của MemoryRepository và PostgreSQL; replay tiếp tục không phát event mới.

## 0.5.0 — Quản lý bộ luật (3b)

- rule_sets có migration riêng và seed chuẩn PUBLISHED idempotent, giữ nguyên hashes/scopes.
- DatabaseRuleSetStore thay tra file khi chấm; cache chỉ các phiên bản PUBLISHED bất biến từ DB.
- GET /rule-sets (engine:read), POST tạo DRAFT và POST /{id}/publish (engine:datasets tạm).
- DTO strict, engine compiler/safety kiểm lúc tạo và kiểm lại trong transaction công bố.
- RULE_SET_INVALID 422 theo trường; RULE_VERSION_UNSAFE, immutable hoặc trùng draft trả 409.
- Công bố + outbox rule_set.published atomic; concurrency chỉ một event; seed không phát.
- Giữ lỗi tra cứu, kết quả golden, engine, quyền nền và các x-pending còn lại.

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
- Add organization-scoped GET routes for a persisted evaluation and its trace by `evaluationId`; keep both milestone latest-read routes unchanged.
- Remove obsolete `rawPenaltyVnd` and `engineAmounts` fields from the POST example; exact pre-rounding penalty remains in `trace.penalty.exact`.
