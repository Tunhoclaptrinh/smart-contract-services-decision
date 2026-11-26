# Changelog — decision

Thay đổi của service này; mới nhất ở trên.

- **chore(decision): service template** — khung FastAPI cùng quy ước với chassis Node (token RS256 qua JWKS, lỗi problem+json, phong bì, `x-request-id`, `/health` có kiểm database), Dockerfile, CI (`verify`: ruff, pytest, đồng bộ ma trận quyền; `image`: build và chạy), 8 test của khung
