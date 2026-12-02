# Service `decision`

Thẻ của service: AI và người đọc tệp này trước khi sửa mã. Chủ service cập nhật nó trong cùng commit
với mã.

## Thông tin

| | |
| --- | --- |
| Chủ | TV5 (điền tên, tài khoản GitHub) |
| Cổng mặc định | 3006 (`API_PORT`; trong compose là 3000) |
| Database | `decision` (tài khoản `decision`, `infra/postgres-init.sql` của repo cha) |
| Gọi qua gateway | `/api/v1/evaluations`, `/api/v1/decisions`, `/api/v1/rule-sets` |
| Ngôn ngữ | Python 3.12, FastAPI; engine thay được sau hợp đồng API |
| Thẻ nhiệm vụ | `../btl-backend/docs/nhiem-vu/TV5.md` |

## Sơ đồ mã

| Tệp | Làm gì |
| --- | --- |
| `app/main.py` | Khởi động: tiền tố `/api/v1`, `x-request-id`, CORS, `/health` có kiểm database, phong bì `ok()`; nơi gắn router của service |
| `app/auth.py` | Kiểm token RS256; nếu có JWKS_URL, actor lấy quyền hiện hành từ identity cho mỗi request (không dùng quyền cũ của token), lỗi nguồn quyền trả 503 |
| `app/errors.py` | Lỗi RFC 9457 problem+json, `Problem(status, code)`, lỗi theo trường từ kiểm body |
| `app/db.py` | Kết nối PostgreSQL, `ping()` |
| `app/config.py` | Biến môi trường |
| `contracts/permissions.json` | Bản sao ma trận quyền của repo cha (`scripts/sync_contracts.py`) |
| `tests/test_template.py` | Khung chung: health, phong bì, 401/404 problem, token đúng, giả, hết hạn, HS256, JWKS khi khoá xoay vòng, 400 theo trường |

## Dữ liệu sở hữu (dự kiến, `PHAN_TICH_THIET_KE.md` §3)

| Bảng | Ý nghĩa |
| --- | --- |
| rule-sets | Bộ luật có phiên bản, trạng thái nháp/công bố |
| evaluations | Mỗi lần chấm: mốc, phiên bản luật, mã băm gói dữ kiện, quyết định, số tiền |
| traces | Vết luật của từng lần chấm |
| engine-runs | Lần chạy theo lô (chấm lại khi công bố luật, kiểm chứng trên dữ liệu mẫu) |

## Endpoint (dự kiến, `PHAN_TICH_THIET_KE.md` §6; `openapi.yaml` là bản chi tiết)

| Phương thức, đường dẫn | Quyền | Lỗi nghiệp vụ |
| --- | --- | --- |
| `POST /evaluations` (một mốc, `dryRun`) | service execution, người duyệt | 422 `INVALID_FACTS` |
| `GET /decisions/{milestoneId}`, `GET /decisions/{milestoneId}/trace` | thành viên hợp đồng | 404 |
| `GET /rule-sets`, `POST /rule-sets`, `POST /rule-sets/{id}/publish` | quản trị bộ luật | 422 `RULE_SET_INVALID`, 409 `RULE_VERSION_UNSAFE` |
| `GET /health`, `GET /whoami` (mẫu, bỏ khi có route thật) | công khai / đã đăng nhập | 503 `STORAGE_UNAVAILABLE` |

## Sự kiện

| Phát | Nhận |
| --- | --- |
| `decision.made`, `rule_set.published` | — (execution đẩy chấm lại theo lô qua hàng đợi) |

## Nguồn mã cũ

Xem `../btl-backend/docs/nhiem-vu/TV5.md` mục "Mã cũ để xem và chuyển".

## Rà soát nghiệp vụ

## Cải tiến so với bản cũ

## Đồng bộ quyền lúc chạy (P3)

Khi có `JWKS_URL` (như compose), `actor()` lấy `/permissions/effective` cùng gốc `/api/v1`
của identity bằng Authorization của người gọi, timeout 2 giây. `runtime_permissions` kiểm version,
scope và maxScope trước khi tạo danh sách quyền; không lưu token, không log token, không dùng
bản sao tĩnh thay thế khi identity lỗi. `require()` vì vậy nhận quyền mới ở request kế tiếp.
401/403 từ identity giữ nguyên trạng thái từ chối; mất kết nối hoặc dữ liệu sai trả RFC 9457
503 `PERMISSIONS_UNAVAILABLE`. Dùng `JWT_PUBLIC_KEY` độc lập, không có JWKS_URL, là chế độ test/dev
với ma trận cục bộ. Môi trường nhiều service cần JWKS_URL để nhận thay đổi; không có biến mới.

Decision chưa có adapter bus Node nên đọc trực tiếp snapshot từ chủ, không đọc database khác.
Các service Node nhận `permissions.changed`; cả hai đường dùng cùng ma trận có phiên bản.

Kiểm tra local/CI: `mypy --follow-imports=skip --ignore-missing-imports app`,
`ruff check app tests`, `ruff format --check app tests`, `pytest -q`.
`tests/test_runtime_permissions.py` kiểm thay đổi/reset không restart, timeout, dữ liệu sai,
maxScope và 401/403 từ identity. Kiểu được kiểm cho toàn bộ app; thư viện ngoài được bỏ qua.

## Giai đoạn 1 — engine thuần (BTL-2026-v1)

Engine nằm ở `engine/`, đủ các bước nguồn; chưa phơi endpoint ở PR này, chưa lưu DB hoặc phát bus.
Bảng file, phạm vi sửa và kiểm tra: [PR_ENGINE_1.md](PR_ENGINE_1.md). Không sửa gateway hoặc repo khác.

Quyết định mới của nhóm trưởng được ưu tiên hơn các ghi chú D4 làm tròn cũ trong OpenAPI:
D2 dùng VND nguyên, phân bổ floor/dồn dư mốc cuối, phạt HALF_UP đúng một lần ở cuối; D3 điều kiện
không hợp lệ HOLD/CONDITION_INVALID; D4 ngày theo Asia/Ho_Chi_Minh, legacy không offset là giờ Việt Nam.
Engine nhận trần kỹ thuật từ caller; cấu hình được duyệt `MAX_CONTRACT_VND=100000000000` ở
`app/config.py` không phải mức pháp lý. Tiền phải trả không vượt planned của mốc, không âm. Trần phạt
hợp đồng trên 8% vẫn được chấm, thêm cờ legalWarning. Không lấy dữ kiện từ execution trong lúc chấm.

Giữ tên module/hàm/comment nguồn theo yêu cầu chuyển engine. Các tên biến `_vnd_mn` nay nhận VND;
loader Data Pack ngoài repo đổi đơn vị riêng. Arithmetic tiền dùng tỷ số nguyên chính xác, không float;
Decimal nguyên chỉ là dạng biên để giữ tương thích các chốt. Policy mặc định có quantum 1, HALF_UP.
Profiles/switches nguồn được giữ cho kiểm hồi quy; API sản phẩm không cho caller tự chọn chúng.
Việc chọn profile chạy thật còn là câu hỏi LEAD trong hợp đồng API, chưa tự chốt ở giai đoạn 1.

OpenAPI chưa được đổi schema trong PR engine thuần, ví dụ MS0020 giữ nguyên. Các chỗ phải chốt
khi nối HTTP (dryRun:false trước persistence, rawPenaltyVnd, profile, service identity và tái dùng
hash) được ghi ở PR_ENGINE_1.md. Quyền engine:evaluate đã có trong permissions.json, không cần sửa
hoặc tự ghi đè ma trận. Gắn router tối thiểu trong main.py đã được duyệt cho giai đoạn 2, không làm
sớm ở PR này. Dockerfile hiện chỉ COPY app/contracts; cần nhóm trưởng bổ sung COPY engine trước
khi đưa adapter HTTP vào image; không sửa Dockerfile trong PR feature này.

Golden dùng DATAPACK_DIR ngoài repo; thiếu biến thì SKIP. README có lệnh chạy, cách đổi trần và
phân biệt số tiền nội bộ với dữ liệu triệu đồng nguồn ngoài. Không commit CSV/JSON Data Pack.


## Giai đoạn 2 — adapter HTTP

Đã có POST /api/v1/evaluations: DTO strict theo OpenAPI, kiểm tính nhất quán 422, require engine:evaluate
qua auth hiện hành, FileRuleSetStore tra published ID/version/scope/hash rồi gọi engine. Không gọi
execution, không lưu hoặc phát sự kiện ở giai đoạn 2. `persisted:false`, không evaluationId ở cả hai
chế độ; thiếu dryRun vẫn chấm bình thường. Execution cần biết thiếu evaluationId là chưa lưu.

WORKFLOW đã được nhóm trưởng chọn theo BR-B09, không dùng profile BTC_SUBMISSION cho API.
Các x-pending danh tính execution khi gọi service và việc tái dùng evaluation trùng hash vẫn giữ.
Giai đoạn 3 chỉ được bắt đầu sau khi PR 1 và 2 đã merge; cần kiểm khung outbox trước khi phát event.

Tiền trả ra giữ tên amounts.payableVnd/penaltyVnd/plannedVnd và luôn là chuỗi đồng nguyên.
rawPenaltyVnd bỏ khỏi required/response chính theo phê duyệt; trace.penalty.exact là tỷ số nguyên
chính xác trước làm tròn. Confidence dùng {score,factors}, legalWarning >8 theo các quyết định mới.
Những chỗ này đã cập nhật OpenAPI và cần TV4 cập nhật consumer. Không đổi nguyên liệu của ví dụ
MS0020; ví dụ lịch sử không còn là request/response hợp lệ nguyên văn của phiên bản schema mới.

main.py chỉ thêm import/include_router; Dockerfile chỉ thêm COPY engine engine theo duyệt trực tiếp.
Auth/errors/config/permissions không đổi ở PR 2. Interface RuleSetStore sẵn cho DB, hiện bốn bộ luật
mẫu 1.0.0/16 scope từ cấu trúc workflow sản phẩm, tám luật viết tay theo cơ chế/policy nguồn, không
có bản ghi Data Pack. Thiếu id/version/scope/hash không được thay bằng giá trị tự chế.

Kiểm tra endpoint: pytest thực sự ký JWT, dùng real engine và validate response qua JSON Schema của
OpenAPI; có 200/400/401/403/422, D3/HOLD, lỗi luật/FAILED, dryRun/canonical hashes, điều kiện tranh
chấp WORKFLOW, trần kỹ thuật, legalWarning, no DB/callback và các lỗi tra luật. Thêm PyYAML/jsonschema
ở dev để CI kiểm hợp đồng. Kết quả, endpoint còn thiếu và việc bàn giao: PR_EVALUATIONS_2.md.
