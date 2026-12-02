# decision

Python 3.12 / FastAPI. Engine thuần nằm ở `engine/`; API nhận toàn bộ dữ kiện trong body,
không gọi ngược execution. Hợp đồng: `service/openapi.yaml`; thẻ service: `service/SERVICE.md`.

```sh
python -m pip install -e '.[dev]'
uvicorn app.main:app --host 127.0.0.1 --port 3006
```

## API hiện có (3b)

- `POST /api/v1/evaluations`, quyền `engine:evaluate`: dryRun=true chỉ chấm, persisted=false,
  không evaluationId, không ghi/phát. Mặc định hoặc false: transaction ghi evaluation + trace +
  outbox, trả persisted=true và evaluationId. Cùng ruleSet ID/version và factsSha256 trả đúng bản
  đã lưu, không tạo evaluation hay sự kiện mới. decisionSha256 của bản lưu chứa evaluationId.
- `GET /api/v1/decisions/{milestoneId}` và `/trace`, quyền `engine:read`: bản mới nhất của tổ chức
  trong token; không có hoặc khác tổ chức đều 404 DECISION_NOT_FOUND. ADMIN_AUDITOR không bỏ lọc
  vì grant hiện tại là org. Replay facts của tổ chức khác cũng 404, không lộ bản đã lưu.
- `GET /api/v1/rule-sets` (`engine:read`): catalog bộ luật chung, gồm các phiên bản và scopes.
- `POST /api/v1/rule-sets` (`engine:datasets`): DTO strict id/version/scopes; biên dịch biểu thức và
  engine safety trước khi tạo DRAFT. Lỗi luật 422 RULE_SET_INVALID có trường; trùng draft 409
  RULE_SET_VERSION_EXISTS, ghi đè bản published 409 RULE_VERSION_IMMUTABLE.
- `POST /api/v1/rule-sets/{id}/publish` (`engine:datasets`), body `{version}`: kiểm an toàn lần nữa,
  cập nhật PUBLISHED và ghi outbox rule_set.published cùng transaction. Không an toàn 409
  RULE_VERSION_UNSAFE; công bố lại 409 RULE_VERSION_IMMUTABLE. Thiếu phiên bản 422 RULE_SET_NOT_FOUND.
- `GET /api/v1/health`, `/whoami`: khung có sẵn.

Phân quyền RS256/JWKS và quyền runtime dùng chassis hiện tại. Cần tổ chức hợp lệ trong token để
lưu/đọc; dry run giữ khả năng chấm không lưu. Danh tính service-to-service của execution vẫn x-pending.

## Kho dữ liệu và outbox

`DATABASE_URL` chọn PostgreSQL, `PG_SCHEMA` mặc định decision. Migration riêng ở
`app/domain/migrations/*.sql` chạy transaction/idempotent khi router khởi động, được đóng gói cùng
app nên không cần sửa Dockerfile. Mỗi service chỉ truy cập schema của chính mình. Không DATABASE_URL
thì dùng kho nhớ cùng giao diện, tồn tại trong vòng đời process để test/chạy local không cần DB.

Bảng evaluations giữ toàn bộ facts/result, hashes, phiên bản luật, engine build trong resultJson,
confidence và actor; traces lưu trace cùng transaction. Tiền là text chữ số nguyên đồng. Unique key
là (ruleSetId, ruleSetVersion, factsSha256), index (milestoneId, createdAt DESC). organizationId lấy
claim org của caller; không lấy mã tổ chức tùy ý trong body để chọn vùng dữ liệu.

`BUS_URL` bật relay nền; `OUTBOX_INTERVAL_MS` mặc định 1000. Đây là hai cấu hình bắt buộc thêm vào
app/config.py. Thiếu BUS_URL không tạo relay hay kết nối broker. aio-pika dùng publisher confirms,
exchange topic scw.events bền vững, routing key = type, message persistent. Mỗi lần gửi có timeout,
connection được đóng, worker dừng khi ứng dụng tắt. Broker lỗi không làm POST ghi dữ liệu thất bại.

Relay đọc theo occurredAt rồi event ID; lỗi tăng attempts, giữ đầu hàng đợi để retry; chỉ đánh sentAt
sau confirm. PostgreSQL có advisory lock và row lock để không có hai relay cùng gửi một lô. Delivery
là at-least-once: nếu broker đã nhận nhưng process chết trước commit sentAt, lần sau gửi lại **cùng
ID**, consumer dùng ID để dedupe. Replay POST không enqueue ID sự kiện thứ hai.

decision.made dùng phong bì v1 và data đúng events.json: milestoneId, evaluationId, decision,
payableVnd, penaltyVnd, ruleSetVersion, recipientIds. Subject là {resource: evaluations, id: evaluationId}.
Actor/requestId giữ người gọi đầu tiên. PartyFact hiện chỉ có party ID, chưa có user ID người nhận
thông báo, nên recipientIds=[]; không chuyển mã tổ chức/party thành user ID.

## Bộ luật trong database

Migration 002 tạo rule_sets(id,version,status,sha256,scopes,createdAt,publishedAt), khóa (id,version).
Khi khởi động, FileRuleSetStore chỉ đọc standard.json để seed các bản chuẩn PUBLISHED chưa có, giữ
nguyên sha256/scopes cũ và không ghi đè. API đánh giá dùng DatabaseRuleSetStore, không tra file theo
request. Phiên bản đã công bố bất biến nên cache sau khi đọc DB (preload lúc khởi động), giúp dry run
với bản đã nạp vẫn chạy khi DB tạm mất; cache miss cần DB. Draft không được cache hay sử dụng để chấm.
Các lỗi RULE_SET_NOT_FOUND/UNPUBLISHED/HASH_MISMATCH và RULE_SCOPE_NOT_FOUND giữ nguyên.

POST nhận scopes theo mã scope, mỗi scope có milestoneType và rules theo camelCase; GET trả cấu trúc
lưu với tên cột engine nguyên bản (snake_case). OpenAPI mô tả cả hai. Rule set không có organizationId
nên catalog là chung; quyền đọc/ghi vẫn theo ma trận hiện hành. engine:datasets là quyền ghi tạm;
nếu cần quyền riêng phải bổ sung ở repo cha, không sửa permissions.json ở đây.

rule_set.published dùng source decision, subject {resource: rule-sets, id: ruleSetId}, actor/org của
người công bố và data {ruleSetId,version}, không thêm recipientIds. Seed không phát sự kiện. Lỗi ghi
outbox hoàn tác trạng thái công bố; nhiều lệnh công bố đồng thời chỉ một lệnh thành công.

## Quy tắc engine không đổi

BTL-2026-v1: tiền nguyên đồng, chia floor/dồn dư mốc cuối; phạt HALF_UP đúng một lần; payable không âm
và không vượt planned. requiredCondition sai trả HOLD/CONDITION_INVALID. API timestamp có offset,
ngày theo Asia/Ho_Chi_Minh; loader legacy hiểu thời điểm không offset là giờ Việt Nam.
MAX_CONTRACT_VND mặc định 100000000000 (100 tỷ), là trần kỹ thuật, đổi bằng biến môi trường.
maxPenaltyPct >8 vẫn dùng điều khoản hợp đồng và thêm legalWarning. Profile API là WORKFLOW,
strict_resolution chỉ bên mua đóng tranh chấp. Confidence {score,factors} chỉ giải thích quyết định.

Giữ các tên biến _vnd_mn nhưng giá trị trong Pack là VND; chỉ Pack.load dữ liệu ngoài đổi triệu→đồng.
rawPenaltyVnd không trả qua API; trace.penalty.exact là tỷ số chính xác trước làm tròn. Các ví dụ MS0020
trong OpenAPI được giữ như tài liệu lịch sử; schema hiện tại mới là hợp đồng thực thi.

## Kiểm tra

```sh
python scripts/sync_contracts.py --check
mypy --follow-imports=skip --ignore-missing-imports app
ruff check app tests
ruff format --check app tests
pytest -q
```

Bộ unit test cô lập DATABASE_URL/BUS_URL kế thừa để không đụng dịch vụ đang chạy. Kiểm Postgres thật
cần TEST_DATABASE_URL trỏ tới instance PostgreSQL 17 dùng riêng cho test; mỗi test tự tạo/xoá schema
UUID, không sửa schema dịch vụ khác. Không đặt biến thì các test Postgres SKIP. Không dùng SQLite.

```sh
TEST_DATABASE_URL='postgresql://test@127.0.0.1:<random-port>/postgres' pytest -q
DATAPACK_DIR=/absolute/path/to/extracted-datapack pytest -q
```

Data Pack nằm ngoài checkout (01_data/, 03_labels_sample/, 04_output_templates/); không commit CSV,
nhãn hoặc snapshot. Thiếu DATAPACK_DIR thì hai golden test SKIP rõ ràng; có biến nhưng dữ liệu lỗi
thì thất bại. Engine/golden và mọi ca cũ được giữ; chỉ cập nhật các kỳ vọng persisted/evaluationId/
decisionSha256 của giai đoạn 2 xung đột với hợp đồng mới theo duyệt trực tiếp.
