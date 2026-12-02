# decision

Python 3.12 / FastAPI. Engine thuần nằm ở `engine/`; API nhận toàn bộ dữ kiện trong body,
không gọi ngược execution. Hợp đồng: `service/openapi.yaml`; thẻ service: `service/SERVICE.md`.

```sh
python -m pip install -e '.[dev]'
uvicorn app.main:app --host 127.0.0.1 --port 3006
```

## API hiện có (3a)

- `POST /api/v1/evaluations`, quyền `engine:evaluate`: dryRun=true chỉ chấm, persisted=false,
  không evaluationId, không ghi/phát. Mặc định hoặc false: transaction ghi evaluation + trace +
  outbox, trả persisted=true và evaluationId. Cùng ruleSet ID/version và factsSha256 trả đúng bản
  đã lưu, không tạo evaluation hay sự kiện mới. decisionSha256 của bản lưu chứa evaluationId.
- `GET /api/v1/decisions/{milestoneId}` và `/trace`, quyền `engine:read`: bản mới nhất của tổ chức
  trong token; không có hoặc khác tổ chức đều 404 DECISION_NOT_FOUND. ADMIN_AUDITOR không bỏ lọc
  vì grant hiện tại là org. Replay facts của tổ chức khác cũng 404, không lộ bản đã lưu.
- `GET /api/v1/health`, `/whoami`: khung có sẵn. Quản lý bộ luật là PR 3b riêng.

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
