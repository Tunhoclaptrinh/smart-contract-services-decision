# Giai đoạn 2: POST /evaluations dùng engine thuần và bộ luật có phiên bản

Target `feat/decision-engine-2` → `main`, phụ thuộc PR giai đoạn 1 (`c2ae7b2`). Chỉ mở PR này sau
khi PR 1 đã vào main để diff không gộp engine; không merge trong phiên. Nếu PR 1 được squash/rebase,
rebase riêng phần adapter lên main trước khi mở PR 2. Giai đoạn 3 chưa được triển khai.

POST /api/v1/evaluations nhận toàn bộ SCW_MILESTONE_FACTS_V1, kiểm bằng DTO strict/chassis, tra
published rule set đúng ID/version/scope/hash, gọi engine rồi trả decision, tiền, facts, trace,
confidence và reproducibility. Không gọi execution; engine không đọc database. Auth/JWKS/quyền
vẫn dùng khung hiện hành. Không giả tên, bộ luật, evaluationId hoặc kết quả quyết định.

## Các quyết định đã được nhóm trưởng duyệt

| Điểm | Hành vi giai đoạn 2 / bàn giao TV4 |
| --- | --- |
| dryRun mặc định false | Vẫn chấm bình thường khi caller không gửi dryRun. Cả true/false trả persisted:false và không evaluationId, không lưu/phát sự kiện. Execution phải coi thiếu evaluationId là chưa lưu. Không từ chối vì chưa có persistence |
| Giai đoạn 3 | Non-dry-run sẽ persisted:true + evaluationId và outbox được duyệt; dry-run vẫn không lưu. Chỉ làm sau khi PR 1 và 2 đã merge. OpenAPI đánh dấu x-pending cho giai đoạn này |
| Tiền | Giữ amounts.plannedVnd/payableVnd/penaltyVnd là chuỗi nguyên đồng. Tên tương ứng với planned/amountPayable/penaltyAmount trong yêu cầu không bị đổi tùy tiện |
| rawPenaltyVnd | Bỏ khỏi required và response chính. Giá trị chính xác trước làm tròn là tỷ số rút gọn ở trace.penalty.exact; không dùng float, không floor raw để giấu khác biệt. Đây là thay đổi hợp đồng TV4 phải biết |
| Profile | WORKFLOW, có strict_resolution: chỉ bên mua được đóng tranh chấp, theo BR-B09 và quyền disputes:resolve mà execution đã kiểm. API không dùng BTC_SUBMISSION và không cho request gửi profile/switches |
| Confidence | confidence:{score,factors}; score chuỗi [0,1], giữ nguyên ý nghĩa engine và không ảnh hưởng quyết định |
| Phiên bản/hash | Giữ đường dẫn theo OpenAPI: reproducibility.ruleSet.{id,version,sha256}, reproducibility.factsSha256/decisionSha256, policy và engine build |
| Xác thực/quyền | require(engine:evaluate) từ chassis; quyền đã có trong contracts/permissions.json nên không thêm bản trùng hoặc sửa grant |
| Sửa nền được duyệt | main.py chỉ import/include_router; Dockerfile chỉ thêm COPY engine engine. auth.py/errors.py/config.py/permissions.json không đổi ở PR này |

## File và chức năng

| Tệp | Nội dung |
| --- | --- |
| app/domain/facts.py | Kiểu request đúng camelCase; từ chối unknown field, sai kiểu, float tiền, null không hợp lệ, ngày sai, timestamp HTTP thiếu offset. Điều kiện string không hợp lệ thuộc D3: HOLD thay vì 5xx |
| app/domain/rule_sets.py | Interface RuleSetStore + FileRuleSetStore, version/hash/scope chính xác, chỉ PUBLISHED; không alias/default. Copy rules khi trả để caller không sửa bản published trong cache |
| app/domain/rule_sets/standard.json | Tám luật mẫu viết tay theo cơ chế/policy/đặc tả nguồn, bốn ID sản phẩm phiên bản 1.0.0, 16 scope. Không chứa dòng Data Pack, ID bản ghi, giá trị/hạn hợp đồng hoặc mẫu nhãn |
| app/domain/evaluation.py | Kiểm liên kết dữ kiện 422 theo trường, chuyển sang Pack không đổi đơn vị lần hai, reference event lookup-only, WORKFLOW, tiền/trace/confidence, canonical hashes và engine build. Không DB/bus/callback |
| app/routers/evaluations.py | POST đúng operationId evaluateMilestone/x-permission; gọi ok(request,data) và require có sẵn |
| app/main.py | Hai lệnh import/gắn router tối thiểu theo duyệt; không sửa middleware/auth/errors/health |
| Dockerfile | Đúng một dòng COPY engine engine đã duyệt |
| pyproject.toml | Đóng gói JSON luật mẫu; thêm PyYAML/jsonschema ở dev để kiểm response với OpenAPI |
| tests/test_evaluations.py | Endpoint bằng real RS256 JWT + real engine, success/error, JSON Schema, hashes, thiếu luật, chế độ không lưu, WORKFLOW, reference-only, giới hạn, legalWarning, FAILED/HOLD, 403 trước khi đọc kho luật |
| service/openapi.yaml | persisted, confidence, legalWarning, D2/D3/D4, raw ratio, profile và lỗi tra luật; giữ nguyên hai ví dụ MS0020 cũ |
| README.md, service/SERVICE.md | Cách chạy, trạng thái tạm thời, nguồn luật, bàn giao TV4 và điều kiện mở giai đoạn 3 |

Những tên/shape của OpenAPI có sẵn vẫn giữ: amounts/facts/trace/reproducibility lồng nhau, reasonCode,
selection, ruleId, milestoneStatus. Không tự đổi sang amountPayable hay ruleSetVersion ở root.
Các trường mới/thay đổi phía trên đã được duyệt trực tiếp trong phiên.

Kho luật mẫu dùng ID đang được contract trả: R_GOODS_STD, R_SERVICE_STD, R_SOFTWARE_STD,
R_MAINTENANCE_STD, version 1.0.0. Metadata loại mốc theo workflow API hiện có; luật là dữ liệu mẫu
viết tay, không lấy bản ghi payment_rules.csv. Luật Data Pack phiên bản "1" và mã PR00xx trong ví dụ
lịch sử không được tự alias thành bộ luật sản phẩm. Bản unknown trả 422, không trả "default".

## Kiểm thử

- Python 3.12.16, môi trường cài mới với pip install -e '.[dev]': PASS.
- Không DATAPACK_DIR: **170 passed, 2 skipped**. Có DATAPACK_DIR ngoài checkout: **172 passed**, không skip.
- Gồm 17 test chassis, 65 ca engine theo bước, 41 ca BTL, 47 ca HTTP; giữ nguyên mọi test của PR 1.
- Mọi response 200 trong suite HTTP được kiểm bằng JSON Schema tham chiếu trực tiếp service/openapi.yaml.
- Ruff lint/format (scope app/tests và helper mới), mypy app, permission-matrix sync: PASS.
- Smoke HTTP thật qua uvicorn từ wheel đã cài ngoài checkout: health 200, thiếu token 401, request thường 200 RELEASE/persisted:false, dry-run 200 phạt nửa đồng thành 1 đồng (exact 1/2). Không dùng TestClient cho smoke này. Kiểm tzdata fallback khi OS không có timezone database.
- Engine/policy/config/auth/errors/permissions không đổi so với PR 1. Wheel có JSON kho luật và resource engine; không chứa CSV hoặc golden Data Pack.
- Chưa có Docker ở phiên này, chưa chạy image job local. CI GitHub chưa chạy vì không push/mở PR được khi thiếu credential; không ghi CI xanh thay cho kiểm tra local. Không có E2E đa service.

## Tương thích và việc còn chờ

- Hai ví dụ MS0020 (request và response) giữ nguyên dữ liệu/kết cấu theo yêu cầu. Chúng là ví dụ
  lịch sử, có timestamp không offset, version minh họa "1" và response cũ. Schema hiện tại mới là
  hợp đồng thực thi: HTTP phải có offset, version phải có trong store, response theo persisted/
  confidence/trace.penalty.exact mới. Không thêm ví dụ Data Pack khác.
- Giữ x-pending LEAD/TV4 về danh tính execution khi gọi service-to-service và có tái dùng
  evaluation trùng hash hay không. Không phát hành loại token mới hoặc tự chọn chính sách dedupe.
- Việc execution gửi/đối chiếu hash riêng, nguồn các fact còn x-pending TV4 và việc cho dry-run
  dùng DRAFT chưa được tự quyết. Hiện chỉ published set được chấm; contract đã ghi rõ 422.
- Các mã tra luật 422: RULE_SET_NOT_FOUND, RULE_SET_UNPUBLISHED, RULE_SET_HASH_MISMATCH,
  RULE_SCOPE_NOT_FOUND; field errors vẫn INVALID_VALUE theo chassis. TV4 cần xử lý cùng INVALID_FACTS.
- Không có GET /decisions, /trace, /rule-sets hoặc lưu evaluation ở PR này. Không sửa gateway,
  execution, payment, web hay repo nguồn. Các đường dẫn gateway có sẵn không đổi.
- Không dựng outbox/bảng/migration trước giai đoạn 3. Cần kiểm khung outbox thực tế và báo nếu chưa
  hỗ trợ; không dùng phát sự kiện trực tiếp để thay thế.

Không còn giả định tự chọn về dryRun, raw penalty, profile hoặc confidence: các điểm đó đã được duyệt.
Các câu hỏi còn lại giữ nguyên ở trên, không triển khai ngầm.
