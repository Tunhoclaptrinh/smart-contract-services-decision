# Service decision

| Thuộc tính | Giá trị |
| --- | --- |
| Chủ | TV5 |
| Cổng | 3006, API_PORT/PORT; image dùng 3000 |
| Ngôn ngữ | Python 3.12 / FastAPI |
| Database/schema | DATABASE_URL; PG_SCHEMA mặc định decision |
| Gateway | /api/v1/evaluations, /decisions, /rule-sets (đã có, không sửa) |
| Hợp đồng | openapi.yaml |

## Sơ đồ mã

| Tệp | Trách nhiệm |
| --- | --- |
| app/main.py, auth.py, errors.py, db.py | Chassis khởi động, RS256/JWKS, quyền runtime, RFC 9457, health; không sửa ở 3a |
| app/config.py | Cấu hình cũ, thêm BUS_URL và OUTBOX_INTERVAL_MS=1000 bắt buộc cho relay |
| engine/ | Engine thuần; D2/D3/D4 và MAX_CONTRACT_VND không đổi |
| app/domain/facts.py, evaluation.py | DTO strict và adapter dữ kiện đầy đủ, WORKFLOW, tiền/hashes/confidence; không gọi execution |
| app/domain/persistence.py | evaluationId, decision hash gồm ID, actor và phong bì decision.made |
| app/domain/storage.py | Hai kho Memory/PostgreSQL, transaction ba bảng, unique key, đọc theo tổ chức và relay có khoá |
| app/domain/migrations/001_evaluation_store.sql | Migration riêng, idempotent, Identifier cho schema, chạy khi khởi động |
| app/domain/outbox.py | aio-pika publisher confirms có deadline; relay retry/tắt gọn, không chạy khi thiếu BUS_URL |
| app/domain/runtime.py | Tài nguyên mỗi app; lifecycle của router đã có, không sửa lifecycle chassis |
| app/domain/rule_sets.py, rule_sets/standard.json | FileRuleSetStore cho 3a, luật mẫu viết tay 1.0.0; quản lý DB/API thuộc 3b |
| app/routers/evaluations.py | POST chấm/lưu; GET latest và trace, require theo ma trận hiện hành |
| tests/test_storage.py, test_persistence_api.py, test_outbox.py | Cùng contract cho memory/PG17 thật, rollback, concurrency, tenant scope, event schema, relay lifecycle |
| tests/schemas/event-envelope.v1.json | Bản nguyên văn schema v1 từ repo cha để CI riêng service vẫn kiểm được phong bì |

## Dữ liệu sở hữu

| Bảng | Nội dung / bất biến |
| --- | --- |
| evaluations | UUID, milestone/contract/org, rule set ID/version/hash, facts/decision hashes, decision, tiền text nguyên đồng, legalWarning, confidence, factsJson/resultJson, createdAt, actor |
| traces | evaluationId FK, trace jsonb; ghi cùng evaluation |
| outbox | UUID sự kiện, event jsonb, attempts, sentAt; không xoá bản đã gửi |

Unique evaluations(ruleSetId,ruleSetVersion,factsSha256), index (milestoneId,createdAt DESC).
Transaction INSERT ON CONFLICT trả bản gốc; không tạo trace/outbox thứ hai. Org của bản gốc khác
caller thì 404. Kho nhớ dùng cùng key và transaction staging, tồn tại theo process; PostgreSQL là
kho bền vững. Migrations không phụ thuộc Data Pack hoặc schema của service khác.

## Endpoint đã có

| Phương thức / đường dẫn | Quyền | Hành vi / lỗi |
| --- | --- | --- |
| POST /evaluations | engine:evaluate | Mặc định/false lưu atomic, persisted:true + evaluationId; dryRun:true không ghi/phát; 400/422 facts/luật, 403 thiếu org, 404 replay khác org, 503 STORAGE_UNAVAILABLE |
| GET /decisions/{milestoneId} | engine:read | Kết quả mới nhất của org, 404 DECISION_NOT_FOUND |
| GET /decisions/{milestoneId}/trace | engine:read | Trace của đúng bản mới nhất, cùng lọc org và 404 |
| GET /health, /whoami | công khai / đăng nhập | Khung sẵn có, health 503 khi DB lỗi |

ADMIN_AUDITOR có grant org hiện hành nên không đọc chéo tổ chức. Không sửa permissions.json hay
mở quyền qua tên role. Các GET/POST/publish rule-sets thuộc PR 3b riêng, chưa có ở 3a.

## Sự kiện

| Loại | Transaction / dữ liệu |
| --- | --- |
| decision.made v1 | Cùng evaluation + trace; source decision, subject evaluations/evaluationId, actor người gọi đầu, org từ token, requestId; data milestoneId/evaluationId/decision/payableVnd/penaltyVnd/ruleSetVersion/recipientIds |

RecipientIds hiện [] vì facts không có trường user ID người nhận; không suy mã tổ chức hoặc party
thành user ID. Không phát sự kiện cho dry run hoặc replay. rule_set.published thuộc 3b.

Relay aio-pika lên scw.events (topic/durable), routing key type, message persistent, publisher confirms;
chỉ đánh sentAt khi broker nhận. Lỗi tăng attempts và retry sau OUTBOX_INTERVAL_MS, không làm POST
thất bại. Relay dừng/đóng connection khi ứng dụng tắt. Khoá PostgreSQL tránh hai publisher xử lý cùng
lô; delivery at-least-once, consumer dedupe theo event ID khi crash ở cửa sổ broker ACK/DB commit.

## Rà soát nghiệp vụ

- BR-A01: lọc org trong SQL/kho nhớ; latest + trace cùng thứ tự; không lộ bản khác org qua replay.
- Evaluation, trace và outbox cùng transaction; lỗi ở bất kỳ bước nào không để bản ghi một phần.
- Dedupe chỉ theo key đã duyệt, trả nguyên kết quả/hash/evaluatedAt/ID cũ, không thay actor/sự kiện.
- Engine tiền/quyết định, CONDITION_INVALID, WORKFLOW và trần kỹ thuật giữ nguyên; không dùng web
  để suy quyết định, không gọi ngược execution. decisionSha256 của bản lưu thêm evaluationId đúng spec.
- Dry run không dùng evaluation storage, không có ID; thiếu org vẫn được chấm thử như trước.
- Giữ x-pending còn lại (đặc biệt danh tính service-to-service execution); không tự phát loại token mới.

## Cải tiến so với bản cũ

Tách engine thuần khỏi lưu trữ, thay giao dịch/bus của ứng dụng nguồn bằng kho riêng service và
transactional outbox Python theo phong bì chung. Replay có unique key ở DB, kiểm cạnh tranh và lỗi
rollback thật trên Postgres. Hai backend chạy cùng test contract. Relay có xác nhận và thời hạn gửi,
không chặn transaction HTTP bởi broker. Migrations đóng gói trong app và lifecycle router nên phần
nền giữ nguyên. Ma trận quyền đồng bộ/runtime tiếp tục hoạt động như chassis hiện hành.

## Kiểm tra

Chạy sync_contracts --check, mypy app, ruff check/format app tests, pytest; lệnh đầy đủ ở README.
TEST_DATABASE_URL dùng PostgreSQL 17 riêng cho test, mỗi ca tạo/xoá schema UUID. Không đặt biến vẫn
chạy được bằng memory. DATAPACK_DIR chỉ đọc dữ liệu ngoài; thiếu thì golden SKIP, không commit dữ liệu.
Đã duyệt cập nhật đúng các kỳ vọng cũ về persisted/ID/hash xung đột; không xoá test hoặc sửa engine.
