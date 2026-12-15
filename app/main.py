from fastapi import FastAPI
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



app = FastAPI(
    title="小奕 AI System",
    description="小奕 AI 智能教学助手",
    version="1.0.0",
)

logger = logging.getLogger(__name__)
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
    return {
        "msg": "小奕启动成功"
    }


# ==========================================
# 启动事件
# ==========================================
@app.on_event("startup")
async def startup_event():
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
