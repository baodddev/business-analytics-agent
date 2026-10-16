import json
import logging
import secrets
import time
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import agent, config, db, report

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def require_api_key(x_api_key: str = Header("")):
    # Fail closed: an unset AGENT_API_KEY rejects everything instead of accepting an empty header.
    if not config.AGENT_API_KEY or not secrets.compare_digest(x_api_key.encode(), config.AGENT_API_KEY.encode()):
        raise ApiError(401, "UNAUTHORIZED", "Thiếu hoặc sai X-API-Key.")


app = FastAPI(title="Business Analytics Agent")
protected = [Depends(require_api_key)]


@app.middleware("http")
async def _log_request(request: Request, call_next):
    # One line per request with the backend's trace id, to follow a question across API -> agent logs.
    # For SSE this measures until headers are sent; the "chat ..." line from stream_chat has the full latency.
    started = time.monotonic()
    response = await call_next(request)
    trace = request.headers.get("traceparent") or request.headers.get("x-request-id") or "-"
    log.info("request method=%s path=%s status=%d ms=%d trace=%s", request.method, request.url.path,
             response.status_code, (time.monotonic() - started) * 1000, trace)
    return response


@app.exception_handler(ApiError)
def _api_error(_: Request, e: ApiError):
    return _error(e.status, e.code, e.message)


@app.exception_handler(RequestValidationError)
def _invalid(_: Request, e: RequestValidationError):
    return _error(400, "INVALID_INPUT", "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()))


@app.exception_handler(StarletteHTTPException)
def _http_error(_: Request, e: StarletteHTTPException):
    # e.g. malformed JSON body (400) or unknown route (404), kept in the same error envelope.
    return _error(e.status_code, "INVALID_INPUT" if e.status_code == 400 else "HTTP_ERROR", str(e.detail))


def _llm_error(_: Request, e: Exception):
    log.exception("LLM error")
    return _error(502, "LLM_ERROR", "Không gọi được mô hình AI, vui lòng thử lại sau.")


for _cls in config.LLM_ERRORS:
    app.add_exception_handler(_cls, _llm_error)


@app.exception_handler(SQLAlchemyError)
def _db_error(_: Request, e: SQLAlchemyError):
    log.exception("DB error")
    return _error(503, "DB_ERROR", "Không truy cập được cơ sở dữ liệu.")


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)  # assistant turns can be long Markdown answers


class ScopeIn(BaseModel):
    tenant_id: UUID
    # Exactly one dataset for now: summing several datasets could double-count overlapping uploads.
    dataset_ids: list[UUID] = Field(min_length=1, max_length=1)

    def to_scope(self) -> db.Scope:
        return db.Scope(self.tenant_id, tuple(self.dataset_ids))


def _scope(s: ScopeIn | None) -> db.Scope | None:
    # On Postgres an unscoped query would hit RLS with no tenant and silently return nothing.
    if s is None and db.DIALECT == "postgres":
        raise ApiError(400, "INVALID_INPUT", "scope là bắt buộc")
    return s.to_scope() if s else None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[Turn] = Field(default=[], max_length=50)  # agent only uses the last 20 messages
    scope: ScopeIn | None = None


class ReportRequest(BaseModel):
    from_: date = Field(alias="from")
    to: date
    region: str | None = None
    scope: ScopeIn | None = None

    @model_validator(mode="after")
    def _ordered(self):
        if self.from_ > self.to:
            raise ValueError("'from' phải nhỏ hơn hoặc bằng 'to'")
        return self


@app.get("/health")
def health():
    try:
        db.run_query("SELECT 1")
    except SQLAlchemyError:
        return JSONResponse({"status": "error", "db": "error"}, status_code=503)
    return {"status": "ok", "db": "ok"}


@app.post("/chat", dependencies=protected)
def chat(req: ChatRequest):
    *_, (_, done) = agent.stream_chat(req.message, [t.model_dump() for t in req.history], _scope(req.scope))
    return done


@app.post("/chat/stream", dependencies=protected)
def chat_stream(req: ChatRequest):
    history = [t.model_dump() for t in req.history]
    scope = _scope(req.scope)  # before streaming starts, so a missing scope is a plain 400

    def sse():
        # Headers are already sent once streaming starts, so failures become an `error` event.
        try:
            for event, data in agent.stream_chat(req.message, history, scope):
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        except Exception as e:
            log.exception("stream failed")
            code = "LLM_ERROR" if isinstance(e, config.LLM_ERRORS) else "DB_ERROR" if isinstance(e, SQLAlchemyError) else "INTERNAL_ERROR"
            yield f"event: error\ndata: {json.dumps({'code': code, 'message': 'Xử lý thất bại, vui lòng thử lại.'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/report", dependencies=protected)
def make_report(req: ReportRequest):
    return report.build_report(req.from_, req.to, req.region, _scope(req.scope))
