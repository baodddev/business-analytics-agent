# Business Analytics Agent

Service AI Agent phân tích kết quả kinh doanh. Người dùng hỏi bằng tiếng Việt, agent (LangGraph) tự viết SQL **chỉ đọc**, trả lời kèm số liệu thật, biểu đồ và báo cáo KPI. Được backend ASP.NET gọi qua REST/SSE.

```
Frontend ──► ASP.NET Backend ──REST/SSE + X-API-Key──► Agent (FastAPI + LangGraph) ──read-only──► Database
```

## Cách chạy

### 0. Yêu cầu

- Python 3.12+ (đã chạy trên 3.14)
- Một LLM hỗ trợ tool-calling, qua API tương thích OpenAI:
  - **Local, miễn phí:** [Ollama](https://ollama.com) + `ollama pull qwen2.5:7b`
  - **Hoặc** API key của OpenAI / provider tương thích OpenAI khác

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

Dataset mẫu (Supermarket Sales, Kaggle) không nằm trong repo. Tải về, đặt tại `data/SuperMarketAnalysis.csv`, rồi nạp vào SQLite:

```bash
python setup_db.py
```

Kết quả: file `business_data.db` với bảng `sales` (1000 dòng).

### 3. Cấu hình

Copy `.env.example` thành `.env` rồi điền:

```env
# Ollama local
OPENAI_API_KEY=ollama
OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_MODEL=qwen2.5:7b

# hoặc OpenAI
# OPENAI_API_KEY=sk-...
# OPENAI_BASE_URL=https://api.openai.com/v1
# OPENAI_MODEL=gpt-4o-mini

DATABASE_URL=sqlite:///business_data.db
ALLOWED_TABLES=sales
AGENT_API_KEY=dat-mot-chuoi-bi-mat
```

`AGENT_API_KEY` là secret mà backend ASP.NET phải gửi trong header `X-API-Key`. Để trống thì mọi request đều bị từ chối.

### 4. Chạy service

```bash
uvicorn app.main:app --reload
```

- Kiểm tra: http://localhost:8000/health → `{"status":"ok","db":"ok"}`
- Thử API trên trình duyệt: http://localhost:8000/docs (bấm **Try it out**, thêm header `X-API-Key`)

Thử bằng Python:

```python
import httpx
r = httpx.post("http://localhost:8000/chat",
               json={"message": "Chi nhánh nào có doanh thu cao nhất năm 2020?"},
               headers={"X-API-Key": "dat-mot-chuoi-bi-mat"}, timeout=300)
print(r.json()["answer"])
```

### 5. Chạy test

```bash
pytest
```

Test dùng LLM giả nên không cần Ollama/API key, nhưng cần file `data/SuperMarketAnalysis.csv`.

### 6. Đánh giá độ chính xác với LLM thật

```bash
python -m evals.run
```

Hỏi 15 câu trong `evals/questions.json`, so với đáp án tính bằng SQL, in tỉ lệ đúng. Dùng để so sánh các model.

### 7. Chạy bằng Docker (tuỳ chọn)

```bash
docker build -t ba-agent .
docker run -p 8000:8000 --env-file .env ba-agent
```

Nếu LLM là Ollama chạy trên máy host, đổi `OPENAI_BASE_URL=http://host.docker.internal:11434/v1`.

### Lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| `FileNotFoundError: data/SuperMarketAnalysis.csv` | Chưa tải dataset (bước 2) |
| `/health` trả `503` | Chưa chạy `python setup_db.py`, hoặc `DATABASE_URL` sai |
| `401 UNAUTHORIZED` | Thiếu header `X-API-Key` hoặc khác `AGENT_API_KEY` trong `.env` |
| `502 LLM_ERROR` | Ollama chưa chạy (`ollama serve`), sai `OPENAI_BASE_URL`/`OPENAI_MODEL`, hoặc API key sai |
| Câu trả lời chứa `{"name": "run_sql", ...}` hoặc số liệu sai | Model quá nhỏ, không gọi tool được (vd. `llama3.2` 3B chỉ đúng 3/15 câu eval). Đổi sang model mạnh hơn |

## API (cho backend)

Mọi endpoint trừ `/health` cần header `X-API-Key`. Lỗi luôn có dạng `{"error": {"code", "message"}}`: `400 INVALID_INPUT`, `401 UNAUTHORIZED`, `502 LLM_ERROR`, `503 DB_ERROR`.

| Endpoint | Request | Response |
|---|---|---|
| `POST /chat` | `{"message": "...", "history": [{"role": "user"\|"assistant", "content": "..."}]}` | `{"answer", "charts", "sql", "usage"}` |
| `POST /chat/stream` | như `/chat` | SSE: `step`, `token`, `chart`, `done` (= response `/chat`), `error` |
| `POST /report` | `{"from": "2019-01-01", "to": "2019-12-31", "branch": null}` | `{"period", "kpis", "sections", "summary"}` |
| `GET /health` | | `{"status": "ok", "db": "ok"}` |

- `answer`/`summary` là Markdown. Chart có dạng `{"type": "bar"|"line"|"pie", "title", "x", "y", "data": [...]}`.
- Agent **không lưu lịch sử**: backend lưu và gửi lại `history` mỗi lượt (agent dùng 10 lượt gần nhất).
- Dùng DB của backend thay cho SQLite: đặt `DATABASE_URL` với một user **chỉ có quyền SELECT** và có timeout truy vấn.

### Gọi từ ASP.NET

```csharp
// Program.cs
builder.Services.AddHttpClient("agent", c =>
{
    c.BaseAddress = new Uri(builder.Configuration["Agent:BaseUrl"]!);   // http://localhost:8000
    c.DefaultRequestHeaders.Add("X-API-Key", builder.Configuration["Agent:ApiKey"]);
    c.Timeout = TimeSpan.FromMinutes(3);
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
