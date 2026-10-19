# Business Analytics Agent

Service AI Agent phân tích kết quả kinh doanh. Người dùng hỏi bằng tiếng Việt, agent (LangGraph) tự viết SQL **chỉ đọc**, trả lời kèm số liệu thật, biểu đồ và báo cáo KPI. Được backend ASP.NET gọi qua REST/SSE.

```
Frontend ──► ASP.NET Backend ──REST/SSE + X-API-Key + X-Data-Token──► Agent (FastAPI + LangGraph)
                  ▲                                                        │
                  └──── POST /internal/agent/query (SQL + X-Data-Token) ───┘
                  │
                  ▼ role chỉ đọc + RLS
               Database
```

Agent **không có quyền truy cập DB**. Mọi câu SQL được gửi sang backend kèm data token do backend ký; backend tự quyết định tenant/dataset theo token, kiểm tra lại SQL rồi mới chạy. Hợp đồng phía backend: [`docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md`](docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md).

## Cách chạy

### 0. Yêu cầu

- Python 3.12+ (đã chạy trên 3.14)
- Một LLM provider có API tương thích OpenAI, với model hỗ trợ tool-calling

### 1. Cài đặt

```bash
git clone <repo-url>
cd business-analytics-agent
python -m venv venv
```

Kích hoạt venv:

| Hệ điều hành | Lệnh |
|---|---|
| Windows (PowerShell) | `venv\Scripts\Activate.ps1` |
| Windows (Git Bash) | `source venv/Scripts/activate` |
| Linux / macOS | `source venv/bin/activate` |

```bash
pip install -r requirements.txt
```

### 2. Dữ liệu

```bash
python setup_db.py
```

Lệnh này sinh dataset mô phỏng (xem mục [Dataset](#dataset)) và tạo ra:
- `business_data.db`: SQLite, bảng `fact_sales` khoảng 31.600 dòng. Chỉ test và eval dùng file này (qua backend giả `tests/fake_backend.py`); service thật đọc dữ liệu qua backend.
- `data/sales.csv`: cùng dữ liệu, có thể upload thẳng vào ProfitBrain. Tên cột trùng với các trường chuẩn của `fact_sales` nên bước map cột là 1-1.

### 3. Cấu hình

Copy `.env.example` thành `.env` rồi điền:

```env
OPENAI_API_KEY=<api-key-của-provider>
OPENAI_BASE_URL=<base-url-tương-thích-openai>
OPENAI_MODEL=<model-id>

BACKEND_URL=http://localhost:5000
BACKEND_API_KEY=mot-chuoi-bi-mat-khac
SQL_DIALECT=postgres
ALLOWED_TABLES=fact_sales
AGENT_API_KEY=dat-mot-chuoi-bi-mat
```

`AGENT_API_KEY` là secret mà backend ASP.NET phải gửi trong header `X-API-Key`. Để trống thì mọi request đều bị từ chối. `BACKEND_API_KEY` là secret theo chiều ngược lại: agent gửi nó khi gọi endpoint query của backend.

Đặt `LLM_PROVIDER=fake` để chạy với LLM giả không cần mạng hay API key (mỗi câu hỏi: chạy 1 câu SQL đếm giao dịch rồi trả lời theo kết quả; `/report` trả nhận xét cố định). Dùng cho test tích hợp với backend và load test.

### 4. Chạy service

```bash
uvicorn app.main:app --reload
```

- Kiểm tra: http://localhost:8000/health → `{"status":"ok"}`
- Thử API trên trình duyệt: http://localhost:8000/docs (bấm **Try it out**, thêm header `X-API-Key` và `X-Data-Token`). Cần backend đang chạy để agent lấy được dữ liệu.

Thử bằng Python:

```python
import httpx
r = httpx.post("http://localhost:8000/chat",
               json={"message": "Khu vực nào có doanh thu cao nhất năm 2025?"},
               headers={"X-API-Key": "dat-mot-chuoi-bi-mat", "X-Data-Token": "<token-do-backend-ky>"}, timeout=300)
print(r.json()["answer"])
```

### 5. Chạy test

```bash
pytest
```

Test dùng LLM giả và backend giả (`tests/fake_backend.py`, chạy SQL trên SQLite sinh lại từ `setup_db.py`) nên không cần LLM provider hay backend thật.

### 6. Đánh giá độ chính xác với LLM thật

```bash
python -m evals.run
```

Hỏi 53 câu trong `evals/questions.json`, chia 8 nhóm: `co_ban`, `loc`, `xep_hang`, `thoi_gian`, `phai_sinh` (biên lợi nhuận, tỉ trọng, tăng trưởng), `nhieu_luot` (câu hỏi nối tiếp), `bieu_do` (phải trả về biểu đồ), `ngoai_pham_vi` (phải từ chối, có cả prompt injection). Eval đọc `business_data.db` qua backend giả nên không cần backend thật. Đáp án số được tính bằng SQL trên DB và chấp nhận sai số 1%, đọc được cả dạng "233,1 tỷ".

Kết quả in ra: tỉ lệ đúng theo từng nhóm, độ trễ trung bình, token trung bình mỗi câu. Chi tiết từng câu được lưu vào `evals/results/<model>-<thời gian>.json` để so sánh giữa các model hoặc giữa các phiên bản prompt.

### 7. Chạy bằng Docker (tuỳ chọn)

```bash
docker build -t ba-agent .
docker run -p 8000:8000 --env-file .env ba-agent
```

Nếu LLM chạy trên máy host, trong `OPENAI_BASE_URL` dùng `host.docker.internal` thay cho `localhost`.

### 8. Gắn vào backend ProfitBrain

Backend cần endpoint `POST /internal/agent/query` và phải ký data token cho mỗi request gửi sang agent; chi tiết trong [`docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md`](docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md). Backend chạy SQL bằng role chỉ đọc, đặt `app.tenant_id` theo token để RLS lọc tenant, và tự bọc `fact_sales` theo dataset trong token.

### Lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| `503 DB_ERROR` | Backend không chạy, sai `BACKEND_URL`/`BACKEND_API_KEY`, hoặc data token hết hạn/sai (xem log agent) |
| `Không được truy cập bảng: fact_sales` | `.env` cũ còn `ALLOWED_TABLES=sales`, đổi thành `fact_sales` |
| `401 UNAUTHORIZED` | Thiếu header `X-API-Key` hoặc khác `AGENT_API_KEY` trong `.env` |
| `502 LLM_ERROR` | LLM provider không truy cập được, sai `OPENAI_BASE_URL`/`OPENAI_MODEL`, hoặc API key sai |
| Câu trả lời chứa `{"name": "run_sql", ...}` hoặc số liệu sai | Model không hỗ trợ tool-calling tốt. Đổi model và kiểm tra lại bằng `python -m evals.run` |

## API (cho backend)

Mọi endpoint trừ `/health` cần header `X-API-Key`. Lỗi luôn có dạng `{"error": {"code", "message"}}`: `400 INVALID_INPUT`, `401 UNAUTHORIZED`, `502 LLM_ERROR`, `503 DB_ERROR`.

| Endpoint | Request | Response |
|---|---|---|
| `POST /chat` | `{"message": "...", "history": [{"role": "user"\|"assistant", "content": "..."}]}` | `{"answer", "charts", "sql", "usage"}`; `usage` = `{steps, latency_ms, input_tokens, output_tokens}` |
| `POST /chat/stream` | như `/chat` | SSE: `step`, `token`, `chart`, `done` (= response `/chat`), `error` |
| `POST /report` | `{"from": "2025-01-01", "to": "2025-12-31", "region": null}` | `{"period", "kpis", "sections", "summary"}`; `kpis` = `{revenue, gross_profit, gross_margin_pct, orders, units, discount, avg_order_value}` |
| `GET /health` | | `{"status": "ok"}` (chỉ báo service đang chạy, không kiểm tra backend) |

- `answer`/`summary` là Markdown. Chart có dạng `{"type": "bar"|"line"|"pie", "title", "x", "y", "data": [...]}`.
- Ngắt kết nối SSE thì agent không gọi LLM thêm lượt nào; lượt đang chạy dở vẫn chạy cho xong.
- Agent **không lưu lịch sử**: backend lưu và gửi lại `history` mỗi lượt (agent dùng 10 lượt gần nhất; tối đa 50 phần tử, mỗi `content` ≤ 8000 ký tự).
- Header `X-Data-Token` **bắt buộc** trên `/chat`, `/chat/stream`, `/report` (thiếu → `400 INVALID_INPUT`). Đây là token ngắn hạn do backend ký, chứa tenant và dataset của người dùng. Agent không đọc token, chỉ gửi lại nguyên văn khi gọi backend lấy dữ liệu. Trường `scope` trong body cũ không còn dùng.
- Backend từ chối token hoặc không gọi được backend → `503 DB_ERROR` (SSE: event `error` với code `DB_ERROR`).
- Phía backend cần làm gì: xem [`docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md`](docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md).

## Dataset

Dữ liệu mô phỏng chuỗi bán lẻ điện máy tại Việt Nam, từ 01/01/2024 đến 31/12/2025, sinh tất định bằng `setup_db.py` (seed 42: chạy lại luôn ra đúng dữ liệu cũ, nên đáp án eval không đổi).

| Cột | Ý nghĩa |
|---|---|
| `txn_date` | Ngày giao dịch (`YYYY-MM-DD`) |
| `product_code`, `product_name`, `category` | 37 sản phẩm, 7 danh mục: Tivi, Tủ lạnh, Máy giặt, Điều hòa, Điện thoại, Laptop, Gia dụng nhỏ |
| `region` | Miền Bắc, Miền Trung, Miền Nam |
| `channel` | Cửa hàng, Website, Sàn TMĐT, Đại lý |
| `customer_segment` | Cá nhân, Khách hàng thân thiết, Doanh nghiệp |
| `quantity` | Số lượng. Khách doanh nghiệp mua laptop và điều hòa theo lô 2–10 chiếc |
| `revenue` | Doanh thu (VND) = giá niêm yết × số lượng − chiết khấu |
| `cost` | Giá vốn (VND); biên lợi nhuận khác nhau theo danh mục (điện thoại khoảng 4%, gia dụng nhỏ khoảng 31%) |
| `discount` | Chiết khấu (VND), tuỳ theo kênh; khách thân thiết được giảm thêm 2% |

Mỗi dòng là một giao dịch của một sản phẩm. Ràng buộc toàn vẹn được kiểm tra mỗi lần sinh dữ liệu (`_check`): không có giá trị rỗng, số tiền dương, `revenue + discount = giá niêm yết × quantity`, mỗi mã sản phẩm chỉ ứng với một tên và một danh mục.

Các mẫu hình được cài sẵn để agent phát hiện và để demo. Mỗi mẫu đều có test giữ lại trong `tests/test_dataset.py`:
- Doanh thu 2025 tăng khoảng 11% so với 2024.
- Mùa Tết: 3 tuần trước Tết doanh thu tăng mạnh (nhất là Tivi, Tủ lạnh), tuần Tết gần như nghỉ bán. Tháng 01/2025 là tháng cao nhất.
- Điều hòa bán chạy từ tháng 4 đến tháng 7; laptop tăng vào tháng 8 (mùa tựu trường).
- Ngày sale 11/11, 12/12 và Black Friday: kênh Sàn TMĐT tăng vọt và chiết khấu sâu hơn. Tỉ trọng Sàn TMĐT tăng từ 18% lên 28%.
- iPhone 17 bán từ 19/09/2025, kéo doanh số iPhone 16 giảm.
- Bất thường: doanh thu Miền Trung tháng 10/2025 giảm khoảng 77% (bão lũ).
- Bất thường: `TV-SS43` (Samsung 43" đời 2023) xả kho từ 01/10/2025 với giá giảm 30%, bán dưới giá vốn nên lợi nhuận gộp âm.

### Gọi từ ASP.NET

```csharp
// Program.cs
builder.Services.AddHttpClient("agent", c =>
{
    c.BaseAddress = new Uri(builder.Configuration["Agent:BaseUrl"]!);   // http://localhost:8000
    c.DefaultRequestHeaders.Add("X-API-Key", builder.Configuration["Agent:ApiKey"]);
    c.Timeout = TimeSpan.FromMinutes(4);   // agent tự dừng sau ~90 giây + 1 lượt gọi LLM
});

// Gọi thường
var res = await httpClientFactory.CreateClient("agent").PostAsJsonAsync("/chat", new { message, history });
res.EnsureSuccessStatusCode();
var body = await res.Content.ReadFromJsonAsync<JsonElement>();

// Chuyển tiếp SSE về frontend
app.MapPost("/api/chat/stream", async (ChatDto dto, IHttpClientFactory f, HttpContext ctx) =>
{
    var req = new HttpRequestMessage(HttpMethod.Post, "/chat/stream") { Content = JsonContent.Create(dto) };
    using var res = await f.CreateClient("agent").SendAsync(req, HttpCompletionOption.ResponseHeadersRead);
    ctx.Response.ContentType = "text/event-stream";
    await using var stream = await res.Content.ReadAsStreamAsync();
    await stream.CopyToAsync(ctx.Response.Body);
});
```

Thiết kế chi tiết: [`docs/superpowers/specs/2026-10-15-business-analytics-agent-design.md`](docs/superpowers/specs/2026-10-15-business-analytics-agent-design.md)
