# Thiết kế: Backend làm lớp trung gian dữ liệu cho Agent

Ngày: 2026-10-19
Người làm: backend ASP.NET (ProfitBrain). Phía agent đã làm xong trong repo này.
Thay cho: phần "agent đọc DB qua `DATABASE_URL`" trong `2026-10-15-business-analytics-agent-design.md` (mục 2, 6, 8).

## 1. Vì sao

Trước đây agent giữ chuỗi kết nối Postgres và tự `SET LOCAL app.tenant_id` theo trường `scope` mà backend gửi sang. Thiết kế đó có hai điểm yếu:

- Ai có `AGENT_API_KEY` thì chọn được tenant bất kỳ, vì agent tin trường `scope` trong body.
- Agent bị chiếm quyền thì kẻ tấn công có luôn tài khoản DB.

Bây giờ agent **không có quyền truy cập DB**. Tenant và dataset chỉ do backend quyết định, theo người dùng đang đăng nhập, và được đóng vào một **data token** mà chỉ backend đọc được. Agent muốn lấy dữ liệu thì gửi SQL kèm token đó về backend.

**Mục tiêu**
- Lộ `AGENT_API_KEY` hoặc chiếm được agent cũng không đọc được dữ liệu của tenant khác.
- Agent không giữ thông tin đăng nhập DB.
- Agent vẫn viết SQL tự do như cũ, chất lượng trả lời không giảm.

**Không làm**
- Semantic layer (API dạng `get_revenue(region, period)`) thay cho SQL tự do.
- Bỏ guard SQL phía agent: guard vẫn giữ, làm lớp chặn đầu tiên.

## 2. Luồng

```
Frontend ─► Backend ──(1) /chat, /chat/stream, /report + X-API-Key + X-Data-Token──► Agent
               ▲                                                                       │
               └──(2) POST /internal/agent/query + X-API-Key + X-Data-Token (SQL) ─────┘
               │
               ▼ (3) role chỉ đọc + SET LOCAL app.tenant_id + CTE theo dataset
            Postgres
```

1. Backend xác thực người dùng, kiểm tra người dùng được xem dataset đó (như hiện nay khi dựng `scope`), rồi ký data token và gọi agent.
2. Agent gửi mỗi câu SQL (đã qua guard: 1 câu SELECT, chỉ bảng `fact_sales`, có LIMIT) cùng token về backend. Một câu hỏi `/chat` tạo khoảng 2–9 lời gọi (thêm khoảng 6 lời gọi khi cache của agent hết hạn, mỗi 10 phút một lần); `/report` tạo 7 lời gọi.
3. Backend kiểm tra key, token và SQL, chạy SQL trong phạm vi token, rồi trả các dòng kết quả.

## 3. Data token

**Nội dung:** `tenant_id` (uuid), `dataset_id` (uuid, đúng 1 dataset như hiện nay), `version_id` (giá trị `current_version_id` lúc ký, chỉ dùng làm `scope` cho cache, xem mục 5), thời điểm hết hạn.

**Thời hạn:** 5 phút. Agent dừng một câu hỏi sau 90 giây cộng thêm một lượt gọi LLM; `/report` thường xong dưới 1 phút. Token hết hạn giữa chừng thì người dùng nhận `503 DB_ERROR`.

**Cách ký (đề xuất):** dùng ASP.NET Data Protection, không cần JWT vì chỉ backend vừa ký vừa đọc token:

```csharp
var protector = dataProtectionProvider.CreateProtector("AgentDataToken").ToTimeLimitedDataProtector();
string token = protector.Protect(JsonSerializer.Serialize(new { tenantId, datasetId }), TimeSpan.FromMinutes(5));
// Khi nhận lại: protector.Unprotect(token) ném CryptographicException nếu token sai hoặc đã hết hạn → trả 401.
```

Dùng JWT HS256 cũng được, miễn là **secret ký chỉ backend biết**. Agent không bao giờ cần secret này. Không đưa token cho frontend.

Nếu backend chạy nhiều instance, key ring của Data Protection phải được chia sẻ giữa các instance (lưu vào DB/Redis/file dùng chung), để instance nào cũng đọc được token do instance khác ký.

## 4. Thay đổi ở các lời gọi backend → agent

| | Trước | Sau |
|---|---|---|
| `POST /chat`, `/chat/stream`, `/report` | body có `scope: {tenant_id, dataset_ids}` | bỏ `scope`; thêm header `X-Data-Token: <token>` (bắt buộc, thiếu → `400 INVALID_INPUT`) |
| `GET /health` | `{"status": "ok", "db": "ok"}`, 503 khi DB lỗi | `{"status": "ok"}`, không kiểm tra DB hay backend |
| `503 DB_ERROR` | agent không kết nối được DB | backend trả lỗi khác 200/400, không gọi được backend, hoặc token bị từ chối |

Các trường còn lại (`message`, `history`, `from`, `to`, `region`) và response giữ nguyên. Agent bỏ qua `scope` nếu body vẫn gửi, nên có thể chuyển đổi từ từ: gửi thêm header trước, xoá `scope` sau.

## 5. Endpoint `POST /internal/agent/query`

### Request

```
POST /internal/agent/query
X-API-Key: <AgentQuery:ApiKey>     ← bằng BACKEND_API_KEY trong .env của agent; khác AGENT_API_KEY
X-Data-Token: <token>
Content-Type: application/json

{"sql": "SELECT region, SUM(revenue) AS revenue FROM fact_sales GROUP BY region LIMIT 200", "params": {}}
```

- `sql`: một câu SELECT trên bảng logic `fact_sales` (11 cột: `txn_date, product_code, product_name, category, region, channel, customer_segment, quantity, revenue, cost, discount`). Không có comment, không có dấu `;` ở cuối.
- `params`: object `tên → string`, thường rỗng. Chỉ `/report` dùng `{"region": "Miền Trung"}`. Trong SQL, tham số được viết là `@region`, đúng kiểu placeholder của Npgsql. Bind mọi tham số dưới dạng `text`. Ngày tháng được agent ghi thẳng vào SQL dưới dạng literal `'2025-01-01'`.

### Xử lý (theo thứ tự)

1. **Key:** so `X-API-Key` với `AgentQuery:ApiKey` bằng `CryptographicOperations.FixedTimeEquals`. Sai, hoặc cấu hình để trống → `401`.
2. **Token:** `Unprotect`. Sai hoặc hết hạn → `401`.
3. **Kiểm tra SQL (bắt buộc):**
   - Sau khi bỏ khoảng trắng đầu, câu lệnh phải bắt đầu bằng `SELECT` hoặc `WITH` (không phân biệt hoa thường).
   - Không chứa ký tự `;`.
   - Dài tối đa 20.000 ký tự.
   - Vi phạm → `400 SQL_REJECTED`.

   **Vì sao phải chặn `;`:** role `profitbrain_agent` đã bị thu quyền `set_config()`, nhưng **lệnh `SET app.tenant_id = '...'` thì role nào cũng chạy được**. Npgsql chấp nhận nhiều câu lệnh trong một command, nên một chuỗi kiểu `SELECT 1; SET app.tenant_id = '<tenant khác>'; SELECT ...` sẽ vượt qua RLS. Guard phía agent đã chặn trường hợp này, nhưng backend không được dựa vào agent. Đây là quy tắc quan trọng nhất của endpoint.
4. **Bọc phạm vi dataset:** thêm một CTE tên `fact_sales` lên đầu câu SQL để che bảng thật:
   ```sql
   WITH fact_sales AS (
     SELECT txn_date, product_code, product_name, category, region, channel, customer_segment,
            quantity, revenue, cost, discount
     FROM current_sales WHERE dataset_id = '<dataset_id từ token>'
   ) <sql>
   ```
   Nếu `sql` bắt đầu bằng `WITH` hoặc `WITH RECURSIVE`, gộp vào cùng mệnh đề: `WITH [RECURSIVE] fact_sales AS (...), <phần còn lại sau WITH>`. Có thể ghi thẳng `dataset_id` vào SQL vì đó là `Guid` lấy từ token đã kiểm tra. Bản tham chiếu: `scoped_sql` trong `tests/fake_backend.py`.
5. **Chạy:**
   - Mở kết nối bằng **role chỉ đọc `profitbrain_agent`**, với một connection string riêng (ví dụ `ConnectionStrings:AgentReadOnly`), không dùng role của app.
   - `BEGIN`, rồi `SET LOCAL app.tenant_id = '<tenant_id từ token>'` (Guid, ghi thẳng vào được), rồi chạy câu lệnh với `CommandTimeout = 10`.
   - Đọc tối đa **5000 dòng** rồi dừng. Câu SQL của LLM đã có `LIMIT 200`; câu của `/report` trả tối đa 1 dòng mỗi ngày trong khoảng báo cáo.
   - Kết thúc bằng `ROLLBACK`.
6. **Trả kết quả.**

### Response

`200`:
```json
{"rows": [{"region": "Miền Bắc", "revenue": 183000000000.0}, ...], "scope": "<dataset_id>:<version_id>"}
```
- `scope`: chuỗi định danh dữ liệu mà token được đọc. Hai request đọc cùng dữ liệu phải có cùng `scope`; dữ liệu đổi (upload phiên bản mới) thì `scope` phải đổi. Đề xuất: lúc ký token, đọc `current_version_id` của dataset và cho vào token cùng `dataset_id`; khi trả kết quả, ghép thành `"<dataset_id>:<version_id>"` lấy từ token. Như vậy không tốn thêm truy vấn nào.
  - Agent dùng `scope` để cache phần mô tả dữ liệu đưa cho LLM (cột, dữ liệu mẫu, giá trị của các cột phân loại) trong 10 phút. Khi cache còn, mỗi câu hỏi chỉ tốn 1 lời gọi để dựng phần này thay vì khoảng 7.
  - Cache an toàn vì `scope` chỉ đến từ response của backend sau khi token đã được kiểm tra, nên người không có token hợp lệ của dataset đó không bao giờ đọc được bản cache của nó.
  - Thiếu `scope` thì agent vẫn chạy, chỉ là không cache.
- Mỗi dòng là một object `{tên cột: giá trị}`, giữ thứ tự cột.
- `date` → `"YYYY-MM-DD"`. `timestamp` → ISO 8601.
- `numeric`, `bigint`, `int` → số JSON.
- `null` → `null`.
- Kiểu khác (interval, uuid, …) → chuỗi.
- Không bao giờ để lỗi serialize làm hỏng response.

Lỗi, luôn theo dạng `{"error": {"code", "message"}}`:

| Status | code | Khi nào | Agent làm gì |
|---|---|---|---|
| 400 | `SQL_REJECTED` | Vi phạm bước 3 | Đưa `message` cho LLM để LLM sửa SQL |
| 400 | `SQL_ERROR` | `PostgresException` (sai cột, sai kiểu, hết `statement_timeout`, vi phạm read-only…) | Như trên. `message` = `MessageText`, **không lặp lại câu SQL**, không lộ stack trace |
| 401 | `UNAUTHORIZED` | Sai key, token sai hoặc hết hạn | `503 DB_ERROR` cho người dùng |
| 5xx | bất kỳ | Lỗi kết nối DB, lỗi khác | `503 DB_ERROR` cho người dùng |

Agent chờ mỗi lời gọi tối đa 15 giây.

### Hiệu năng

Một câu hỏi `/chat` gọi endpoint này khoảng 2–9 lần, một `/report` gọi 7 lần, lần lượt từng lời gọi. Vì vậy chi phí cố định của mỗi lời gọi cần nhỏ:
- **Pool kết nối:** dùng `NpgsqlDataSource` (có pooling mặc định) cho connection string `AgentReadOnly`. Không mở kết nối mới mỗi lần.
- **Không thêm truy vấn phụ:**
  - Kiểm tra token chỉ là giải mã trong bộ nhớ, không cần tra DB.
  - `BEGIN`, `SET LOCAL` và câu chính có thể gửi trong một batch (`NpgsqlBatch`), để tránh thêm vòng gọi tới DB. `SET LOCAL` không trả dữ liệu, nên batch này không vi phạm quy tắc chặn `;`: quy tắc đó áp dụng cho SQL agent gửi lên, không áp dụng cho batch do backend tự dựng.
- **Đặt backend gần DB:** agent và backend nên nằm cùng mạng nội bộ. Agent giữ kết nối HTTP keep-alive qua một client dùng chung.
- **Chỉ mục:** `fact_sales(dataset_version_id)` phải có index, vì CTE lọc theo dataset qua view `current_sales`.

Mục tiêu: chi phí thêm của backend (ngoài thời gian chạy câu SQL) dưới khoảng 5 ms mỗi lời gọi trong mạng nội bộ.

### Log

Ghi một dòng cho mỗi lời gọi: `tenant_id, dataset_id, ms, số dòng, status`, cùng `traceparent` nếu có. Ghi cả câu SQL nếu chính sách log cho phép (SQL không chứa dữ liệu, chỉ có tham số `region`).

## 6. Database

Role giữ như `tests_pg/init.sql` (bản dựng lại thiết kế tích hợp mục 4.1), nhưng giờ **chỉ backend giữ mật khẩu**:

```sql
CREATE ROLE profitbrain_agent WITH LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '...';
GRANT SELECT ON current_sales, fact_sales, datasets TO profitbrain_agent;   -- xem "nên làm" bên dưới
ALTER ROLE profitbrain_agent SET default_transaction_read_only = on;
ALTER ROLE profitbrain_agent SET statement_timeout = '10s';
ALTER ROLE profitbrain_agent SET idle_in_transaction_session_timeout = '15s';
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
GRANT  EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) TO profitbrain_app;
```

**Nên làm:** cấp cho role quyền trên `current_sales` thôi. Hiện view dùng `security_invoker = true`, nên role phải có quyền trên `fact_sales` và `datasets`. Nhờ vậy câu SQL nào lách được CTE (ví dụ ghi `public.fact_sales`) sẽ đọc được dataset khác **trong cùng tenant**; RLS vẫn chặn tenant khác. Cách sửa: bỏ `security_invoker` và để view thuộc một role không có `BYPASSRLS`. Khi đó `FORCE ROW LEVEL SECURITY` vẫn lọc theo `app.tenant_id` của phiên. Sau đó `REVOKE SELECT ON fact_sales, datasets FROM profitbrain_agent`.

## 7. Mạng và cấu hình

- `/internal/agent/query` **không được mở ra internet**: chặn ở gateway/reverse proxy, hoặc chỉ lắng nghe trên mạng nội bộ mà agent dùng.
- Cấu hình backend:
  - `AgentQuery:ApiKey`
  - `ConnectionStrings:AgentReadOnly`
  - key ring Data Protection dùng chung (khi chạy nhiều instance)
- `.env` của agent:
  - `BACKEND_URL` (ví dụ `http://backend:8080`)
  - `BACKEND_API_KEY` (= `AgentQuery:ApiKey`)
  - `SQL_DIALECT=postgres`
  - xoá `DATABASE_URL`

## 8. Kiểm thử phía backend (tiêu chí nghiệm thu)

1. Token của tenant A chỉ thấy dữ liệu dataset A. Token giả, token hết hạn, sai key → `401`.
2. Token tenant A với SQL `SELECT 1; SET app.tenant_id = '<B>'; SELECT COUNT(*) FROM fact_sales` → `400 SQL_REJECTED`.
3. `INSERT`/`DELETE`/`UPDATE` (kể cả trong CTE) → `400`, không ghi được gì.
4. `SELECT set_config('app.tenant_id', '<B>', false)` → `400 SQL_ERROR` (permission denied).
5. Câu chạy quá 10 giây, ví dụ `SELECT pg_sleep(20)` → `400 SQL_ERROR`, connection trả lại pool bình thường.
6. `SELECT * FROM fact_sales` (không LIMIT) → tối đa 5000 dòng.
7. Ngày ra `"2025-01-01"`, numeric ra số JSON, `age(...)` ra chuỗi.
8. Câu có `WITH` và `WITH RECURSIVE` của LLM vẫn chạy đúng sau khi gộp CTE.
9. End-to-end: frontend hỏi một câu → agent trả lời, log backend có các lời gọi `/internal/agent/query` với đúng tenant.

## 9. Đã làm phía agent (để đối chiếu)

- `app/db.py`: `run_query(sql, token, params)` gọi `POST {BACKEND_URL}/internal/agent/query`. Khi nhận `400`, agent đưa `message` cho LLM; khi nhận mã khác, agent ném `BackendError`, trả cho người dùng thành `503 DB_ERROR`.
- `app/main.py`: header `X-Data-Token` bắt buộc; bỏ `scope`; `/health` không kiểm tra DB nữa.
- `app/report.py`: ghi ngày dạng literal; tham số `@region`; doanh thu theo tháng lấy bằng `GROUP BY txn_date` thay vì tải từng giao dịch.
- Agent cache phần mô tả dữ liệu theo `scope` mà backend trả về (mục 5), không theo token, giữ trong 10 phút.
- `tests/fake_backend.py`: backend giả chạy trên SQLite, làm theo spec này (trừ RLS, role và timeout). Test và `python -m evals.run` dùng nó.
