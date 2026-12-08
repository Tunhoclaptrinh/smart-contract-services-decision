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
| app/main.py, auth.py, errors.py, db.py | Chassis khởi động, RS256/JWKS, quyền runtime, RFC 9457, health; không sửa ở giai đoạn 3 |
| app/config.py | Cấu hình cũ, thêm BUS_URL và OUTBOX_INTERVAL_MS=1000 bắt buộc cho relay |
| engine/ | Engine thuần; D2/D3/D4 và MAX_CONTRACT_VND không đổi |
| app/domain/facts.py, evaluation.py | DTO strict và adapter dữ kiện đầy đủ, WORKFLOW, tiền/hashes/confidence; không gọi execution |
| app/domain/persistence.py | evaluationId, decision hash gồm ID, actor và phong bì decision.made |
| app/domain/storage.py | Hai kho Memory/PostgreSQL, transaction ba bảng, unique key, đọc theo tổ chức và relay có khoá |
| app/domain/migrations/001_evaluation_store.sql | Migration riêng, idempotent, Identifier cho schema, chạy khi khởi động |
| app/domain/outbox.py | aio-pika publisher confirms có deadline; relay retry/tắt gọn, không chạy khi thiếu BUS_URL |
| app/domain/runtime.py | Tài nguyên mỗi app; lifecycle của router đã có, không sửa lifecycle chassis |
| app/domain/rule_sets.py, rule_sets/standard.json | FileRuleSetStore chỉ seed một lần; DatabaseRuleSetStore đọc DB/cache bản immutable, giữ hash chuẩn cũ |
| app/domain/rule_management.py, app/routers/rule_sets.py | DTO strict, compiler/safety, catalog draft/publish với quyền engine:datasets tạm |
| app/domain/migrations/002_rule_sets.sql | Bảng rule_sets khóa id/version; DRAFT/PUBLISHED |
| app/routers/evaluations.py | POST chấm/lưu; GET Evaluation/trace mới nhất và GET theo evaluationId, require theo ma trận hiện hành |
| tests/test_storage.py, test_persistence_api.py, test_outbox.py | Cùng contract cho memory/PG17 thật, rollback, concurrency, tenant scope, Evaluation A/B pinning, event schema, relay lifecycle |
| tests/test_rule_sets_api.py | Memory/PG: seed/hash, DTO/OpenAPI, compiler/safety, quyền, immutable, publish atomic/concurrent và khởi động lại |
| tests/schemas/event-envelope.v1.json | Bản nguyên văn schema v1 từ repo cha để CI riêng service vẫn kiểm được phong bì |

## Dữ liệu sở hữu

| Bảng | Nội dung / bất biến |
| --- | --- |
| evaluations | UUID, milestone/contract/org, rule set ID/version/hash, facts/decision hashes, decision, tiền text nguyên đồng, legalWarning, confidence, factsJson/resultJson, createdAt, actor |
| traces | evaluationId FK, trace jsonb; ghi cùng evaluation; truy vấn đúng evaluationId |
| outbox | UUID sự kiện, event jsonb, attempts, sentAt; không xoá bản đã gửi |
| rule_sets | id/version PK, status DRAFT/PUBLISHED, sha256, scopes jsonb, createdAt, publishedAt; published bất biến |

Unique evaluations(ruleSetId,ruleSetVersion,factsSha256), index (milestoneId,createdAt DESC).
Transaction INSERT ON CONFLICT trả bản gốc; không tạo trace/outbox thứ hai. Org của bản gốc khác
caller thì 404. Kho nhớ dùng cùng key và transaction staging, tồn tại theo process; PostgreSQL là
kho bền vững. Migrations không phụ thuộc Data Pack hoặc schema của service khác.

## Endpoint đã có

| Phương thức / đường dẫn | Quyền | Hành vi / lỗi |
| --- | --- | --- |
| POST /evaluations | engine:evaluate | Mặc định/false lưu atomic, persisted:true + evaluationId; dryRun:true không ghi/phát; 400/422 facts/luật, 403 thiếu org, 404 replay khác org, 503 STORAGE_UNAVAILABLE |
| POST /internal/execution/evaluations | `x-execution-key` nội bộ | Nhận `{facts, notification.members}`; dùng tổ chức bên mua trong facts, chọn BUYER đúng sequence; thiếu/sai khoá 403, chưa cấu hình khoá 503; replay giữ event và người nhận đầu tiên |
| GET /decisions/{milestoneId} | engine:read | Kết quả mới nhất của org, 404 DECISION_NOT_FOUND |
| GET /decisions/{milestoneId}/trace | engine:read | Trace của đúng bản mới nhất, cùng lọc org và 404 |
| GET /evaluations/{evaluationId} | engine:read | Evaluation đã lưu theo đúng UUID; lọc org; ID không tồn tại hoặc ngoài org cùng trả 404 DECISION_NOT_FOUND |
| GET /evaluations/{evaluationId}/trace | engine:read | Trace qua khóa evaluationId; response có evaluationId; lọc org và cùng mã 404 |
| GET /rule-sets | engine:read | Catalog chung; đầy đủ phiên bản/scopes |
| POST /rule-sets | engine:datasets | Tạo DRAFT sau compile/safety; strict DTO 400, RULE_SET_INVALID 422, trùng version 409 |
| POST /rule-sets/{id}/publish | engine:datasets | Compile/safety lại; cập nhật + outbox atomic, unsafe/immutable 409, thiếu version 422 |
| GET /health, /whoami | công khai / đăng nhập | Khung sẵn có, health 503 khi DB lỗi |

ADMIN_AUDITOR có grant org hiện hành nên không đọc chéo tổ chức. Không sửa permissions.json hay
mở quyền qua tên role. engine:datasets là quyền ghi tạm đã duyệt; cần quyền riêng thì bổ sung ở repo cha.

## Sự kiện

| Loại | Transaction / dữ liệu |
| --- | --- |
| decision.made v1 | Cùng evaluation + trace; source decision, subject evaluations/evaluationId, actor từ JWT hoặc service:execution, org từ JWT hoặc buyerId trong facts, requestId; data milestoneId/evaluationId/decision/payableVnd/penaltyVnd/ruleSetVersion/recipientIds; factsSha256 là SHA-256 của facts đã lưu, decisionSha256 là SHA-256 của kết quả đánh giá đã lưu |

| rule_set.published v1 | Cùng cập nhật PUBLISHED; source decision, subject rule-sets/id, actor/org/requestId; data ruleSetId/version, không recipientIds |

API công khai dùng recipientIds `[]`; API nội bộ lấy userId từ notification.members của Execution,
chỉ chọn BUYER có milestones chứa đúng sequence, loại trùng theo thứ tự. Metadata thông báo nằm
ngoài facts và hai mã băm. Không phát sự kiện cho dry run, replay hoặc seed luật chuẩn.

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
- rule_sets seed idempotent từ luật mẫu trong repo, không Data Pack; bản cũ giữ nguyên sha256/scopes.
- Compiler và safety engine dùng nguyên; unsafe draft 422, publish unsafe 409 RULE_VERSION_UNSAFE.
- Publish dùng row lock, trạng thái + outbox một transaction; published không sửa hoặc công bố lại.
- Catalog dùng chung vì bảng không có org; engine:datasets tạm cho ghi, engine:read cho đọc.
- Cache chỉ bản PUBLISHED immutable từ DB; preload khi khởi động, cache miss tra DB, không cache draft.
- Execution dùng khoá nội bộ đã chốt ở repo cha; route JWT công khai giữ quyền hiện hành.

## Cải tiến so với bản cũ

Tách engine thuần khỏi lưu trữ, thay giao dịch/bus của ứng dụng nguồn bằng kho riêng service và
transactional outbox Python theo phong bì chung. Replay có unique key ở DB, kiểm cạnh tranh và lỗi
rollback thật trên Postgres. Hai backend chạy cùng test contract. Relay có xác nhận và thời hạn gửi,
không chặn transaction HTTP bởi broker. Migrations đóng gói trong app và lifecycle router nên phần
nền giữ nguyên. Quản lý luật chuyển từ file sang kho có phiên bản, seed không ghi đè, compile/safety
ở cả tạo và công bố, có outbox riêng khi publish. Ma trận quyền đồng bộ/runtime tiếp tục hoạt động như chassis hiện hành.

## Kiểm tra

Chạy sync_contracts --check, mypy app, ruff check/format app tests, pytest; lệnh đầy đủ ở README.
TEST_DATABASE_URL dùng PostgreSQL 17 riêng cho test, mỗi ca tạo/xoá schema UUID. Không đặt biến vẫn
chạy được bằng memory. DATAPACK_DIR chỉ đọc dữ liệu ngoài; thiếu thì golden SKIP, không commit dữ liệu.
Đã duyệt cập nhật đúng các kỳ vọng cũ về persisted/ID/hash xung đột; không xoá test hoặc sửa engine.

## Loại mốc do quản trị tạo

Contract giữ mã `type` của danh mục mốc và đóng gói `ruleScope = <ruleSetId>:<type>` (`service/src/contracts/package.ts`, `withEvaluationTerms` trong chassis). Loại mốc mới có thể chưa có trong scope của release đã ký.

`app/domain/evaluation.py` chuyển cả loại mốc vào resolver. `app/domain/rule_sets.py` chỉ tạo scope tạm khi loại đó không có ở bất kỳ scope nào của đúng release và ruleScope đúng dạng contract gửi. Lấy giao của mọi scope sau khi bỏ tiền tố ID/phạm vi, giữ nguyên toàn bộ điều kiện, công thức, ưu tiên và cờ active; phải có đúng 8 luật chung. Với bốn release chuẩn, đó là B10..B80: tranh chấp, từ chối, sai thẩm quyền, thiếu chứng từ, thiếu duyệt, phạt trễ, đủ điều kiện và ELSE giữ lại. Đổi ID sang phạm vi mốc mới để engine tra đúng; không ghi scope hay sửa release, sha256, dữ kiện đã ký.

Loại đã biết nhưng ruleScope sai vẫn trả 422; mốc mới gửi scope không khớp hoặc không tìm được đúng 8 luật chung cũng trả 422 RULE_SCOPE_NOT_FOUND. Hash release được kiểm trước fallback. FileRuleSetStore và DatabaseRuleSetStore dùng chung quy tắc. Không sửa engine hoặc luật/golden Data Pack.

Đã tái hiện 4 ca HTTP 422 trước sửa. `test_evaluations.py` kiểm mốc mới trên bốn release, scope sai và pin hai hash của facts viết tay trước sửa; `test_custom_scope.py` kiểm cả hai store, giữ nguyên scope/hash cũ và không đoán khi luật không đồng nhất.
