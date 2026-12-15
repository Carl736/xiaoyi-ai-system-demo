#现有的textbook_search是项目内部的函数，别的进程不能直接通过mcp调用，
# Server负责把这个函数注册成一个MCP工具，让独立的Client可以发现并调用
#检索逻辑仍由原函数完成，Server不重复实现检索
from app.config import settings
import json
from contextlib import redirect_stdout
from mcp.server.fastmcp import FastMCP
from app.db.database import AsyncSessionLocal
from app.vectorstore.faiss_db import vector_store
from app.vectorstore.BM25_db import bm25_store
from app.service.textbook_tool import (
    SIMILARITY_THRESHOLD,
    textbook_search as project_textbook_search,
)
import sys

#MCP是独立进程。和FsatAPI的Py进程不共享内存，所以FastAPI已加载的FAISS、BM25索引，Server不会自动出现
#这段代码让Server启动时从磁盘读入FAISS再用metadata建立BM25检索索引
#用stdout是因为FAISS加载会用print输出状态，而stdio的stdout要留给MCP协议传消息；
#普通输出混进去会让Client误认为是协议信息
with redirect_stdout(sys.stderr):
    vector_store.load(settings.settings.faiss_index_base)
    bm25_store.build(vector_store.metadata)

#建立工具注册器，负责登记工具，响应Client的tools/list 和tools/call请求
mcp=FastMCP("xiaoyi-textbook-server")

@mcp.tool()#把这个工具登记到MCP工具表里，工具名字叫。。。
async def textbook_search(
        question:str,
        user_id:int,
        document_ids:list[str] |None=None,
        top_k:int=3,
        threshold:float = SIMILARITY_THRESHOLD,
)->str:
    """搜索指定用户有权访问的教材内容

    Args:
        question:用户提出的问题。
        user_id:发起请求的用户id。
        document_ids:可选的教材ID列表。
        top_k:最多返回的检索片段数。
        threshold:向量检索相似度阈值。
    """
    async with AsyncSessionLocal() as db:
        results = await project_textbook_search(
            question=question,
            user_id=user_id,
            db=db,
            document_ids=document_ids,
            top_k=top_k,
            threshold=threshold,
        )

    return json.dumps(results,ensure_ascii=False)
if __name__=="__main__":
    mcp.run(transport="stdio")
