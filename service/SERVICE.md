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
| `app/auth.py` | Kiểm token RS256 (JWKS hoặc `JWT_PUBLIC_KEY`), `actor`, `require("<quyền>")` theo ma trận quyền |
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
