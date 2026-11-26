# Hướng dẫn cho AI (và người) làm việc trong repo decision

Service quyết định của Smart Contract Workflow: nhận **gói dữ kiện của một mốc**, chấm theo **một phiên
bản bộ luật**, trả quyết định (RELEASE, HOLD, PENALTY, REJECT), số tiền và **vết luật**. Viết bằng
Python (FastAPI). Cursor, Codex đọc `AGENTS.md`, tệp đó trỏ về đây.

## 1. Thư mục cùng cấp

```
<thư mục làm việc>/
├── codecash/            MÃ CŨ, chỉ đọc (engine cũ ở ../codecash/apps/engine)
├── btl-backend/         repo cha: tài liệu chung ở ../btl-backend/docs
├── btl-backend-decision/  repo này
└── …
```

Không có `../codecash` hay `../btl-backend` thì dừng, nhắc người dùng clone đúng tên thư mục.
**Không sửa, không commit trong `../codecash`.**

## 2. Đọc gì trước

| Cần | Đọc |
| --- | --- |
| Việc của mình | `../btl-backend/docs/NHIEM_VU.md`, `../btl-backend/docs/nhiem-vu/TV5.md` |
| Thẻ service: dữ liệu, endpoint, sơ đồ | `service/SERVICE.md`, `service/openapi.yaml` |
| Quy tắc nghiệp vụ, API, saga | `../btl-backend/docs/PHAN_TICH_THIET_KE.md` (BR-B01…B07, §6, §7, §8) |
| Vì sao decision là service riêng, engine thay được | `../btl-backend/docs/LUAN_CU_KIEN_TRUC.md` §2.1b |
| Nghiệp vụ gốc: engine 9 bước, luật, tính tiền | `../codecash/docs/NGHIEP_VU.md` §5–7 |
| Mã cũ giữ, sửa gì | `../btl-backend/docs/TAN_DUNG_CODECASH.md` §4.4 |

## 3. Được sửa ở đâu

| Được sửa (`feat/…` → `main`) | Cần nhóm trưởng duyệt |
| --- | --- |
| `engine/` (engine chuyển từ mã cũ), `app/routers/`, `app/domain/`, `migrations/`, `tests/`, `service/**`, `README.md`, `pyproject.toml` (thêm thư viện) | `app/auth.py`, `app/errors.py`, `app/main.py` (khung chung), `.github/**`, `Dockerfile`, `contracts/permissions.json` (chỉ đồng bộ bằng `scripts/sync_contracts.py`) |

Khung chung (`auth.py`, `errors.py`, `main.py`) làm giống chassis Node: token RS256 qua JWKS, lỗi RFC 9457
problem+json, phong bì `{ success, data, requestId }`, `x-request-id`, `/api/v1/health` có kiểm
database. Thiếu gì ở khung thì báo nhóm trưởng.

## 4. Quy tắc mã

- Định danh, chú thích tiếng Anh; tài liệu tiếng Việt. Mã sạch, không nhắc dự án cũ trong chú thích.
- Tiền: `Decimal` hoặc chuỗi số nguyên đồng; **không bao giờ `float`**. Làm tròn theo quyết định D4
  (`../btl-backend/docs/DINH_VI_SAN_PHAM.md` §7).
- Lỗi nghiệp vụ: `raise Problem(422, "INVALID_FACTS")`; nhiều lỗi theo trường dùng tham số `errors`.
- Mọi route trả `ok(request, data)` (phong bì); route cần đăng nhập dùng `Depends(actor)` hoặc
  `Depends(require("<quyền>"))` theo `contracts/permissions.json`.
- Engine là **hàm thuần**: không đọc database, không gọi mạng; nhận gói dữ kiện, trả quyết định + vết.
  Mọi lần đổi engine phải chạy bộ kiểm hồi quy (`tests/golden`) và giữ nguyên kết quả, trừ thay đổi đã
  ghi ở D4 hoặc nhật ký quyết định.
- Mỗi quyết định lưu kèm phiên bản bộ luật và mã băm gói dữ kiện để tái lập.

## 5. Lệnh

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 3006      # Swagger: http://127.0.0.1:3006/api/docs
ruff check app tests && ruff format --check app tests && pytest -q   # phải xanh trước khi PR
python scripts/sync_contracts.py               # khi ma trận quyền ở repo cha đổi
```

## 6. Git

- Nhánh `feat/decision-<việc>` từ `main`; không commit thẳng `main`.
- Conventional Commits, tiếng Anh: `feat(decision): evaluate a milestone from a fact bundle`.
- `git add <tệp cụ thể>`; không commit `.env`, `.venv`.
- Không thêm dòng ghi công AI vào commit hay PR. Chỉ push, mở PR khi người dùng bảo.
