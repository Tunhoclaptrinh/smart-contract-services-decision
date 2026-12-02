# Giai đoạn 1: chuyển engine thuần (BTL-2026-v1)

Target `feat/decision-engine-1` → `main`, baseline `4743d42`. Một PR riêng, không merge. Giai đoạn 2/3 không gộp vào PR này.

Giữ nguyên tên module, hàm và comment nguồn theo yêu cầu tác giả; các khác biệt nghiệp vụ chỉ là D2, D3, D4, trần kỹ thuật và legalWarning. Đường dẫn package/resource và cấu hình đóng gói thay đổi để cài engine độc lập.

## Bảng đối chiếu

Nguồn dưới `apps/engine/`, đích dưới repo decision. Dòng sau là số dòng hiện tại; phần nguyên văn kiểm bằng git diff --no-index.

| File cũ | File mới | Dòng cũ/mới | Sửa gì / lý do |
| --- | --- | ---: | --- |
| `codecash_engine/__init__.py` | `engine/__init__.py` | 21/21 | Nguyên văn, byte-for-byte; giữ thuật toán và chú thích |
| `codecash_engine/amounts.py` | `engine/amounts.py` | 71/74 | D2: công thức tiền chính xác bằng tỷ số nguyên, chốt HALF_UP/quantum VND; giữ nguyên settlement và amount guards |
| `codecash_engine/bindings.py` | `engine/bindings.py` | 68/68 | Nguyên văn, byte-for-byte; giữ thuật toán và chú thích |
| `codecash_engine/checks.py` | `engine/checks.py` | 94/98 | D3: chấp nhận reason CONDITION_INVALID chỉ khi điều kiện thật sự sai, vẫn kiểm scope/HOLD/tiền và đầy đủ token |
| `codecash_engine/confidence.py` | `engine/confidence.py` | 127/129 | D4: ngày dùng cho ranh giới trễ lấy theo giờ Việt Nam; thuật toán/điểm/trọng số nguyên bản |
| `codecash_engine/controls.py` | `engine/controls.py` | 78/78 | Nguyên văn, byte-for-byte; giữ thuật toán và chú thích |
| `codecash_engine/events.py` | `engine/events.py` | 107/109 | D4: cắt as-of theo thời điểm đã chuẩn hóa, không so text có offset khác nhau |
| `codecash_engine/expressions.py` | `engine/expressions.py` | 335/343 | D2: chế độ exact cho số học tiền dùng Fraction; giữ compiler AST, whitelist, hàm công khai và cơ chế báo lỗi |
| `codecash_engine/pack.py` | `engine/pack.py` | 68/82 | D2/D4: loader ngoài đổi triệu→đồng; Pack nhận VND; chuẩn hóa timestamp trước sort/dedupe, không sửa caller rows |
| `codecash_engine/pipeline.py` | `engine/pipeline.py` | 166/177 | D3, trần kỹ thuật, legalWarning: thêm guard bắt buộc max_contract_vnd, fail-closed CONDITION_INVALID, cờ >8; giữ thứ tự và logic các bước |
| `codecash_engine/policy.py` | `engine/policy.py` | 480/483 | Đường dẫn resource trong package mới; không tự tìm Data Pack khi nạp policy; D2 biên dịch phép tiền chính xác, cơ chế policy giữ nguyên |
| `codecash_engine/requirements.py` | `engine/requirements.py` | 42/42 | Nguyên văn, byte-for-byte; giữ thuật toán và chú thích |
| `codecash_engine/rules.py` | `engine/rules.py` | 149/149 | D2: điều kiện dùng số học chính xác; cơ chế first-match, fallback, trace và payment guard nguyên bản |
| `codecash_engine/safety.py` | `engine/safety.py` | 169/169 | D2: bước tiền biên là 1 VND; nguyên lưới/thuật toán kiểm luật |
| `codecash_engine/schedule.py` | `engine/schedule.py` | 31/44 | D4: parser/normalizer giờ Việt Nam, max timestamp theo instant, tính ngày địa phương; hàm cũ và phép ngày lịch giữ nguyên |
| `codecash_engine/sequence.py` | `engine/sequence.py` | 48/50 | D4: so sánh instant/ngày Việt Nam; nguyên toàn bộ mã cảnh báo và điều kiện phát hiện |
| `codecash_engine/structure.py` | `engine/structure.py` | 92/92 | Nguyên văn, byte-for-byte; giữ thuật toán và chú thích |
| `codecash_engine/trace.py` | `engine/trace.py` | 57/82 | D3/D4: kiểm token/argument, bắt lỗi token thành missing; reason invalid ở pipeline; ngày as-of theo giờ Việt Nam |
| `policy/case4_btc.json` | `engine/policy/case4_btc.json` | 365/368 | D2 quantum 1; D3 thêm reason CONDITION_INVALID/ON_HOLD, các chính sách còn lại nguyên bản |
| `rule_language.json` | `engine/rule_language.json` | 557/577 | D2 mô tả tiền là VND; giữ tên biến/binding/ngôn ngữ luật |
| — | `engine/vnd.py` | mới | D2 tỷ số nguyên, làm tròn, floor/dồn dư; trần kỹ thuật dạng tham số, không đọc môi trường trong engine |
| `server.py`, `cli.py`, `benchmark.py` | không chuyển | — | HTTP/CLI/báo cáo nộp bài ngoài engine thuần; HTTP mới là giai đoạn 2 |
| `dataset.py`, `validate_rules.py` | không chuyển | — | Nhập ZIP/CSV từ web và công cụ CLI kiểm luật; Pack.load chỉ đọc dữ liệu ngoài cho golden, compiler/safety trong package đã giữ |
| `pdf_geometry.py`, `sample_contract.py`, `templates/sample-{vi,en}.json` | không chuyển | — | Dựng PDF, văn bản hợp đồng mẫu; không phải luật hay phụ thuộc của pipeline decision |
| Data Pack, CSV, golden JSON nguồn | không chuyển | — | Dữ liệu tổng hợp không công khai trong repo này; chỉ đọc từ ngoài khi kiểm thử |

## Phạm vi ngoài engine

- `app/config.py`: chỉ thêm max_contract_vnd từ MAX_CONTRACT_VND, default 100000000000 (100 tỷ), đã được nhóm trưởng duyệt trong phiên. Đây là trần kỹ thuật, không phải pháp lý. README hướng dẫn đổi biến.
- `pyproject.toml`: đóng gói engine cùng policy/catalogue; thêm tzdata cho D4 trên máy thiếu IANA database. Không chỉnh CI, Dockerfile hoặc cấu hình lint.
- `tests/test_engine_stages.py`: chuyển 65 test handwritten nguồn, đổi import/keyword trần và kỳ vọng D2, format theo scope CI. Không dùng dữ liệu tổng hợp.
- `tests/test_btl_engine.py`: thêm kiểm BTL mỗi quy định có ca thường và biên; không mạng/DB; confidence, sandbox, static safety và bất biến.
- `tests/golden/test_datapack.py`: 2 golden tests đọc DATAPACK_DIR; không đặt biến thì SKIP rõ ràng. Có biến thì không im lặng bỏ qua lỗi đường dẫn/nhãn.
- `service/SERVICE.md`, README: trạng thái engine-only, đơn vị tiền, dữ kiện, trần và các việc cần duyệt cho adapter sau.
- Không sửa auth.py/errors.py/main.py/permissions.json, gateway, repo khác hoặc mã nguồn chỉ đọc. Ví dụ MS0020 và toàn bộ service/openapi.yaml giữ nguyên ở giai đoạn engine-only.

## Kiểm thử

- Môi trường sạch Python 3.12.16, `pip install -e '.[dev]'`: PASS.
- Baseline: 17 test khung chung PASS. Sau chuyển: **123 passed, 2 skipped** (không DATAPACK_DIR); có DATAPACK_DIR: **125 passed**. Hai ca bỏ qua có thông báo rõ, không cần Docker.
- 65 ca theo bước nguồn +41 ca BTL; mọi test khung chung còn nguyên. Mỗi D2/D3/D4, trần kỹ thuật và legalWarning có ca thường/biên.
- Golden bên ngoài: 20 nhãn công khai, bất biến và confidence của 405 mốc PASS. Không chép nhãn hoặc snapshot vào repo.
- Kiểm đối chiếu thêm với frozen golden 405 mốc bên repo chỉ đọc: mọi trường ngoài tiền giữ nguyên; thời điểm bằng nhau sau chuẩn hóa D4; 7 mốc đổi payable/penalty do D2 (1 đồng thay 10.000 đồng), không đổi quyết định/lý do/bằng chứng. Không cập nhật golden nguồn.
- `ruff check app tests engine/vnd.py`, `ruff format --check app tests engine/vnd.py`, `mypy --follow-imports=skip --ignore-missing-imports app`, permission-matrix sync check: PASS. Đây là scope lint/format CI hiện có cộng helper mới; các module nguồn giữ định dạng gốc.
- Kiểm AST/tokens: đủ 18 module, mọi class/hàm và comment nguồn đều được giữ. Năm module byte-for-byte nguyên văn.
- Build/cài wheel ngoài checkout: PASS, có engine/policy/catalogue; ZoneInfo hoạt động với tzdata fallback khi bỏ timezone database OS. Wheel không chứa CSV/golden Data Pack.
- Auth/errors/main/permissions/OpenAPI và repo nguồn chỉ đọc không đổi. `app/config.py` chỉ thêm đúng cấu hình đã được duyệt; phạm vi file kiểm trước commit.
- Chưa có Docker ở phiên này; chưa chạy image job local. CI GitHub chỉ xác nhận được sau push. Phiên hiện không có GitHub credential/gh/ssh; nếu push không được, bàn giao commit và body PR này, không tự ghi CI xanh.

## Quyết định đã chốt cho PR giai đoạn 2

- Request không có dryRun hoặc dryRun:false vẫn chấm, không bị từ chối. Giai đoạn 2 trả persisted:false,
  không evaluationId, không lưu/phát sự kiện. Execution coi thiếu evaluationId là chưa lưu. Giai đoạn 3
  mới persisted:true/evaluationId cho non-dry-run, sau khi PR 1 và 2 đã merge.
- rawPenaltyVnd bỏ khỏi required/response chính; số chính xác trước làm tròn ở trace.penalty.exact,
  dạng tỷ số nguyên. Giữ tên amounts.payableVnd/penaltyVnd/plannedVnd theo hợp đồng đang có.
- Profile API là WORKFLOW/strict_resolution, chỉ bên mua được đóng tranh chấp, theo BR-B09;
  không cho caller chọn profile và không dùng BTC_SUBMISSION cho API.
- Confidence API dùng {score,factors}, score chuỗi [0,1], không thay đổi quyết định.
- main.py import/include_router tối thiểu và đúng dòng COPY engine engine trong Dockerfile đã được
  duyệt cho PR 2. Không làm sớm ở PR engine-only này.
- Giữ nguyên hai ví dụ MS0020. Chúng là ví dụ lịch sử; schema cập nhật ở PR 2 ghi rõ yêu cầu offset,
  phiên bản bộ luật có thật và shape response mới. TV4 cần biết thay đổi raw/persisted/confidence.

## Câu hỏi còn giữ nguyên cho LEAD/TV4

- Danh tính execution khi gọi service-to-service và có tái dùng evaluation trùng hash hay không:
  giữ x-pending, không tự quyết, không tạo token hoặc cơ chế dedupe mới.
- Việc execution gửi hash riêng để đối chiếu, nguồn các fact còn x-pending TV4 và việc dry-run có
  được dùng DRAFT hay không vẫn chưa chốt. Hiện chỉ published set được dùng như hợp đồng đã viết.
- Giai đoạn 3 cần kiểm khung outbox đã hỗ trợ hay chưa; nếu chưa có thì dừng, không tự dựng.

Các thay đổi triển khai của quyết định API nằm riêng ở PR 2, không gộp vào PR 1. Không có giả định
mới về dữ kiện, rate/cap hay danh tính service. Trần 100 tỷ đã được duyệt riêng và là trần kỹ thuật.

## Diff stat từng file

Lệnh: `git diff --no-index --stat <file nguồn> <file mới>`; exit 1 là có khác biệt. Không chép dataset vào bằng chứng.

### `__init__.py`

```text
0 files changed (identical)
```

### `amounts.py`

```text
.../workspace/btl-backend-decision/engine}/amounts.py       | 13 ++++++++-----
 1 file changed, 8 insertions(+), 5 deletions(-)
```

### `bindings.py`

```text
0 files changed (identical)
```

### `checks.py`

```text
.../workspace/btl-backend-decision/engine}/checks.py           | 10 +++++++---
 1 file changed, 7 insertions(+), 3 deletions(-)
```

### `confidence.py`

```text
.../workspace/btl-backend-decision/engine}/confidence.py            | 6 ++++--
 1 file changed, 4 insertions(+), 2 deletions(-)
```

### `controls.py`

```text
0 files changed (identical)
```

### `events.py`

```text
.../workspace/btl-backend-decision/engine}/events.py                  | 4 +++-
 1 file changed, 3 insertions(+), 1 deletion(-)
```

### `expressions.py`

```text
.../btl-backend-decision/engine}/expressions.py    | 30 ++++++++++++++--------
 1 file changed, 19 insertions(+), 11 deletions(-)
```

### `pack.py`

```text
.../workspace/btl-backend-decision/engine}/pack.py | 24 +++++++++++++++++-----
 1 file changed, 19 insertions(+), 5 deletions(-)
```

### `pipeline.py`

```text
.../workspace/btl-backend-decision/engine}/pipeline.py    | 15 +++++++++++++--
 1 file changed, 13 insertions(+), 2 deletions(-)
```

### `policy.py`

```text
.../workspace/btl-backend-decision/engine}/policy.py             | 9 ++++++---
 1 file changed, 6 insertions(+), 3 deletions(-)
```

### `requirements.py`

```text
0 files changed (identical)
```

### `rules.py`

```text
.../codecash_engine => /workspace/btl-backend-decision/engine}/rules.py | 2 +-
 1 file changed, 1 insertion(+), 1 deletion(-)
```

### `safety.py`

```text
.../workspace/btl-backend-decision/engine}/safety.py                    | 2 +-
 1 file changed, 1 insertion(+), 1 deletion(-)
```

### `schedule.py`

```text
.../workspace/btl-backend-decision/engine}/schedule.py  | 17 +++++++++++++++--
 1 file changed, 15 insertions(+), 2 deletions(-)
```

### `sequence.py`

```text
.../workspace/btl-backend-decision/engine}/sequence.py         | 10 ++++++----
 1 file changed, 6 insertions(+), 4 deletions(-)
```

### `structure.py`

```text
0 files changed (identical)
```

### `trace.py`

```text
.../btl-backend-decision/engine}/trace.py          | 37 ++++++++++++++++++----
 1 file changed, 31 insertions(+), 6 deletions(-)
```

### `policy/case4_btc.json`

```text
.../workspace/btl-backend-decision}/engine/policy/case4_btc.json     | 5 ++++-
 1 file changed, 4 insertions(+), 1 deletion(-)
```

### `rule_language.json`

```text
.../engine/rule_language.json                      | 40 ++++++++++++++++------
 1 file changed, 30 insertions(+), 10 deletions(-)
```
