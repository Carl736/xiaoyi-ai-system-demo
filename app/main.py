from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import logging
from app.core.logging_config import configure_logging
configure_logging()
from app.vectorstore.faiss_db import vector_store
from app.vectorstore.BM25_db import bm25_store
from app.vectorstore.index_registry import (
    VERSIONS_ROOT,
    read_active_pointer,
    validate_version_artifacts,
)
from app.api import chat, user, pdf, document
from app.config import settings
from app.db.init_db import init_db
from app.db.database import AsyncSessionLocal
from app.service.agent_run_service import recover_interrupted_agent_runs
from fastapi import FastAPI, Request
import re
import time
from uuid import uuid4
from app.core.request_context import request_id_context


app = FastAPI(
    title="小奕 AI System",
    description="小奕 AI 智能教学助手",
    version="1.0.0",
)

logger = logging.getLogger(__name__)

#中间件会在每个http请求经过FAST api后运行
@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    incoming_request_id = request.headers.get("X-Request-ID", "")

    if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", incoming_request_id):
        request_id = incoming_request_id
    else:
        request_id = uuid4().hex

    context_token = request_id_context.set(request_id)
    started_at = time.perf_counter()

    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id

        logger.info(
            "HTTP request completed method=%s path=%s status_code=%s elapsed_ms=%.1f",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - started_at) * 1000,
        )
        return response
    except Exception:
        logger.exception(
            "HTTP request failed method=%s path=%s elapsed_ms=%.1f",
            request.method,
            request.url.path,
            (time.perf_counter() - started_at) * 1000,
        )
        raise
    finally:
        request_id_context.reset(context_token)

# ==========================================
# 注册路由
# ==========================================

app.include_router(chat.router)

app.include_router(user.router)

app.include_router(pdf.router)

app.include_router(document.router)


# ==========================================
# 静态文件
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

app.mount(
    "/static",
    StaticFiles(
        directory=BASE_DIR / "static"
    ),
    name="static"
)


# ==========================================
# 根路径
# ==========================================

@app.get("/")
async def root():
    return FileResponse(BASE_DIR / "static" / "index.html")


# ==========================================
# 启动事件
# ==========================================
@app.on_event("startup")
async def startup_event():
    await init_db()

    async with AsyncSessionLocal() as db:
        recovered_run_count = await recover_interrupted_agent_runs(db)

    if recovered_run_count:
        logger.warning(
            "启动时发现并标记了中断的 Agent 运行 count=%s",
            recovered_run_count,
        )

    pointer = read_active_pointer()

    #没有指针时使用旧配置
    if pointer is None:
        index_base = settings.settings.faiss_index_base
        logger.info("没有活动索引指针，使用配置中的索引")
    #有指针时，取出版本号并校验
    else:
        version_id = pointer["active_version"]
        manifest = validate_version_artifacts(version_id)#校验
        index_base = VERSIONS_ROOT / version_id / manifest["index_base"]
        logger.info("从活动版本加载索引，version_id=%s", version_id)

    vector_store.load(str(index_base))
    logger.info("FAISS 加载成功")

    bm25_store.build(vector_store.metadata)
    logger.info("BM25 加载成功")
