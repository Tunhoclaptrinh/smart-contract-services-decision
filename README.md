# decision

Service quyết định của Smart Contract Workflow: chấm một mốc theo một phiên bản bộ luật, ra quyết định,
số tiền và vết luật. Python (FastAPI). Thẻ service: `service/SERVICE.md`; hướng dẫn: `CLAUDE.md`.

```bash
pip install -e ".[dev]" && pytest -q
uvicorn app.main:app --reload --port 3006
```

## Giai đoạn 1: engine thuần (BTL-2026-v1)

Trong PR giai đoạn 1, `engine/` giữ các module/hàm của engine nguồn. Chưa gắn HTTP router, chưa có bảng evaluation,
chưa phát sự kiện. Không gọi execution hoặc database. `app/auth.py`, `app/errors.py`, `app/main.py`
không đổi trong giai đoạn này. Các giai đoạn sau đi bằng PR riêng; giai đoạn lưu/sự kiện chờ cả hai
PR đầu được merge.

- Tiền đầu vào/đầu ra là số nguyên đồng. Các tên biến luật lịch sử có hậu tố `_vnd_mn` vẫn giữ để
  tương thích DSL, nhưng giá trị trong `Pack(...)` là **VND**, không phải triệu đồng. Không tự đổi
  hằng số tiền của một luật; luật sản phẩm phải viết hằng số theo VND.
- Tính công thức tiền bằng tỷ số của các số nguyên (`Fraction`), không float và không phụ thuộc
  precision của Decimal. Chốt phạt HALF_UP một lần tới 1 đồng, sau đó tính phải trả từ phạt đã chốt.
  `Decimal` nguyên được giữ ở biên engine để các chốt/kiểu cũ tiếp tục dùng được. `raw_penalty` là
  tỷ số chính xác nội bộ trước làm tròn, không phải một trường tiền được trả qua HTTP ở bước này.
- `split_planned_vnd()` chia tỷ lệ bằng phép chia nguyên xuống, dồn dư vào mốc cuối. Một lần chấm
  dùng số tiền mốc đã nhận, không phân bổ lại điều khoản của hợp đồng.
- `required_condition` không hợp lệ trả HOLD/CONDITION_INVALID và không chi. ELSE, first-match,
  chốt điều kiện/thẩm quyền và chốt số tiền vẫn giữ.
- Thời điểm được quy về `Asia/Ho_Chi_Minh` trước khi sắp xếp/so sánh; đầu vào legacy không offset
  được hiểu là giờ Việt Nam. Hạn/ân hạn tính theo ngày lịch. HTTP yêu cầu offset là việc của adapter
  giai đoạn 2; engine không làm máy chủ HTTP. `tzdata` hỗ trợ máy thiếu timezone database hệ thống.
- `maxPenaltyPct > 8` không thay tỷ lệ/trần của hợp đồng, chỉ thêm `legalWarning: true` vào kết quả.
  Trần kỹ thuật không phải giới hạn pháp lý.

### Trần kỹ thuật

`Settings().max_contract_vnd` đọc `MAX_CONTRACT_VND`, mặc định **100000000000 VND (100 tỷ đồng)**.
Đây là cấu hình duy nhất thêm vào `app/config.py`, đã được nhóm trưởng duyệt. Đổi bằng:

```sh
export MAX_CONTRACT_VND=200000000000
```

Caller truyền giá trị này qua keyword bắt buộc `max_contract_vnd` của `evaluate`/`evaluate_all`.
Engine không đọc biến môi trường, không tự chọn giới hạn; mỗi khoản chi vẫn không được vượt giá trị
planned của mốc. Hợp đồng vượt trần hoặc planned vượt giá trị hợp đồng bị từ chối bằng `ValueError`
có mã; adapter giai đoạn 2 chuyển sang lỗi nghiệp vụ 422 theo chassis.

### Kiểm tra không cần Docker

```sh
python -m pip install -e '.[dev]'
ruff check app tests engine/vnd.py
ruff format --check app tests engine/vnd.py
mypy --follow-imports=skip --ignore-missing-imports app
pytest -q -ra
python scripts/sync_contracts.py --check
```

Giữ định dạng/chú thích các module engine đã chép; không định dạng lại toàn bộ mã nguồn chỉ để chuyển
repo. Lệnh lint/format cho `app tests` là đúng scope CI hiện có; helper VND mới được kiểm thêm.
Các test theo bước giữ 65 ca nguồn với sửa kỳ vọng D2 và bổ sung trần đầu vào; test BTL kiểm từng
quy định, ranh giới, confidence, sandbox, an toàn và tính thuần.

### Golden từ Data Pack ngoài repo

**Không đưa Data Pack vào git.** Chỉ đặt đường dẫn tới thư mục đã giải nén ở ngoài checkout:

```sh
DATAPACK_DIR=/absolute/path/to/extracted-datapack pytest -q -ra tests/golden
DATAPACK_DIR=/absolute/path/to/extracted-datapack pytest -q -ra
```

Thư mục có `01_data/`, `03_labels_sample/`, `04_output_templates/`. Không đặt biến thì hai test golden
SKIP với thông báo rõ, không làm đỏ CI. Có biến nhưng đường dẫn sai/thiếu dữ liệu thì test thất bại.
Chỉ `Pack.load()` đổi dữ liệu tiền triệu của nguồn ngoài sang VND; `Pack(...)` không tự đoán đơn vị.
Golden giữ nguyên toàn bộ nhãn ngoài tiền; riêng tiền phạt/chi của nhãn PENALTY áp D2 bằng phép chia
nguyên độc lập. Không cập nhật đáp án để bỏ qua sai khác quyết định, lý do, bằng chứng hoặc số đếm.

[Bảng đối chiếu và mô tả PR giai đoạn 1](service/PR_ENGINE_1.md).


## Giai đoạn 2: POST /evaluations

`POST /api/v1/evaluations` nhận SCW_MILESTONE_FACTS_V1 đúng `service/openapi.yaml`, trả phong bì
chassis và yêu cầu RS256/JWKS + quyền `engine:evaluate` hiện hành. Khung auth/errors không đổi;
main.py chỉ import/gắn router, Dockerfile chỉ thêm COPY engine, đều đã được duyệt. Engine nhận toàn
bộ dữ kiện từ body; không gọi execution. Chassis có thể đọc JWKS/quyền từ identity như trước.

```sh
uvicorn app.main:app --host 127.0.0.1 --port 3006
curl -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  --data-binary @facts.json http://127.0.0.1:3006/api/v1/evaluations
```

`facts.json` là gói dữ kiện thực của caller, không phải Data Pack đưa vào checkout. Các test endpoint
trong `tests/test_evaluations.py` dùng dữ kiện nhỏ viết tay và kiểm response bằng schema OpenAPI.

Các quyết định đã được duyệt:

- `dryRun` mặc định false. Cả hai chế độ đều chấm thật; giai đoạn 2 luôn trả `persisted:false` và
  không có `evaluationId`, không lưu và không phát sự kiện. Execution phải coi thiếu evaluationId
  là chưa được lưu; không được làm hỏng luồng chỉ vì request không gửi dryRun.
- Giai đoạn 3 mới lưu/phát sự kiện cho request thường: persisted:true và evaluationId. Dry run
  luôn không lưu. Chỉ triển khai giai đoạn 3 sau khi hai PR đầu đã merge.
- Profile cố định **WORKFLOW**, thêm strict_resolution: chỉ bên mua được đóng tranh chấp (BR-B09).
  Caller không được gửi profile/switches/policy hay luật thay thế.
- Tên trường hiện có giữ nguyên: `amounts.plannedVnd`, `amounts.payableVnd`, `amounts.penaltyVnd`
  đều là chuỗi đồng nguyên. `rawPenaltyVnd` không còn trong response/required; tỷ số chính xác nằm
  ở `trace.penalty.exact` (ví dụ viết tay: `1/2`). Đây là reference penalty trước làm tròn, độc lập
  với luật thắng; HOLD vẫn có thể có reference penalty dù penaltyVnd thực tế bằng 0.
- `confidence:{score,factors}` dùng trực tiếp hai giá trị của engine. Score là chuỗi trong [0,1],
  không thay quyết định. `legalWarning:true` chỉ có khi trần phạt hợp đồng >8.
- Ngày hạn là YYYY-MM-DD; occurredAt qua HTTP có offset Z hoặc +/-HH:MM, tối đa 6 chữ số phần lẻ.
  Ví dụ MS0020 cũ giữ nguyên như yêu cầu nhưng là ví dụ lịch sử, cần offset/version hiện hành khi
  dùng với API mới; response example cũ cũng không thay thế schema hiện tại.

RuleSetStore là interface có thể thay bằng DB. FileRuleSetStore hiện đọc duy nhất các luật mẫu
viết tay ở `app/domain/rule_sets/standard.json`: bốn ID đang dùng bởi contract, version `1.0.0`,
16 scope. Không tự đọc CSV, không alias version `1`, không tạo bộ luật default. Lookup id/version/
scope hoặc sha256 không khớp trả 422 với code và errors theo trường. Bộ luật chưa PUBLISHED cũng
bị từ chối cho đến khi việc chạy thử draft được LEAD quyết định.

`reproducibility.factsSha256` băm canonical JSON của body đúng các trường đã gửi, bỏ duy nhất dryRun;
không thêm default trước khi băm. `reproducibility.ruleSet` gồm ID/version/hash đã tra được;
`decisionSha256` không chứa thời điểm/requestId. Engine build băm source/policy/catalogue để tái lập.
Referenced events chỉ phục vụ tra cứu, không được tính thành bằng chứng của mốc.

[Body PR và bàn giao TV4](service/PR_EVALUATIONS_2.md). Nhánh 2 phụ thuộc commit engine của nhánh 1;
chỉ mở PR 2 vào main sau khi PR 1 đã vào main để diff không gộp engine. Không merge trong phiên này.
