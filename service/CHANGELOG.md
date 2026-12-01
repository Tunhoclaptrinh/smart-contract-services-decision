# Changelog — decision

Thay đổi của service này; mới nhất ở trên.

- **chore(decision): service template** — khung FastAPI cùng quy ước với chassis Node (token RS256 qua JWKS, lỗi problem+json, phong bì, `x-request-id`, `/health` có kiểm database), Dockerfile, CI (`verify`: ruff, pytest, đồng bộ ma trận quyền; `image`: build và chạy), 8 test của khung

## Unreleased

- Read current versioned permission grants from identity on authenticated requests when JWKS_URL is configured; fail closed on invalid or unavailable snapshots.
- Validate scopes and role ceilings instead of retaining stale token or startup grants.
