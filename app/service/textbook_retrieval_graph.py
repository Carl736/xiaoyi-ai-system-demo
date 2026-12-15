from typing import TypedDict,Annotated
from sqlalchemy.ext.asyncio import AsyncSession
from operator import add
import json
from app.core.llm_client import client
from app.service.agent_tool import TOOLS, execute_tool_resilient
from app.service.memory_service import get_chat_history,get_user_memories,select_history_with_budget,summary_process,get_recent_summary,create_or_update_summary
import logging
from langgraph.graph import StateGraph,START,END
from langgraph.config import get_stream_writer
from app.service.agent_tool import _execute_with_retry,execute_tool_resilient
from langchain_core.runnables import RunnableConfig
logger = logging.getLogger(__name__)

class TextbookRetrievalState(TypedDict):
    # 输入：
    question: str
    user_id: int
    document_ids: list[str] | None
    top_k: int
    # 图运行数据
    results: list[dict]
    degraded:bool#表示是否进入过降级检索

async def initial_search(state:TextbookRetrievalState,config:RunnableConfig):
    question=state["question"]
    user_id=state["user_id"]
    document_ids=state["document_ids"]
    top_k=state["top_k"]
    db = config["configurable"]["db"]

    results=await _execute_with_retry(
        tool_name="textbook_search",
        arguments={"question":question,"top_k":top_k},
        user_id=user_id,
        db=db,
        document_ids=document_ids,
        threshold_override=0.25#首次检传0.25，
    )

    return {
        "results":results
    }



async def degraded_search(state:TextbookRetrievalState,config:RunnableConfig):
    question = state["question"]
    user_id = state["user_id"]
    document_ids = state["document_ids"]
    top_k = state["top_k"]*2
    db = config["configurable"]["db"]

    logger.info(
        "触发降级重查，user_id:%s,top_k变为:%s,阈值变为:%s",
        user_id,
        top_k,
        0.15,

    )
    results=await _execute_with_retry(
        tool_name="textbook_search",
        arguments={"question":question,"top_k":top_k},
        user_id=user_id,
        db=db,
        document_ids=document_ids,
        threshold_override=0.15
    )

    return{
        "top_k":top_k,
        "results":results,
        "degraded":True,
    }




def route_after_initial_search(state:TextbookRetrievalState)->str:
    if not state["results"]:
        return "degraded_search"
    return "return_results"


workflow=StateGraph(TextbookRetrievalState)

workflow.add_node("initial_search",initial_search)
workflow.add_node("degraded_search",degraded_search)

workflow.add_edge(START,"initial_search")
workflow.add_edge("degraded_search",END)

workflow.add_conditional_edges(
    "initial_search",
    route_after_initial_search,
    {
        "degraded_search":"degraded_search",
        "return_results":END,
    }
)
compiled_graph=workflow.compile()

#生成图的调用方，要有人把问题，用户身份和数据库会话加进去并读取图发出的事件
async def run_textbook_retrieval(
        question:str,
        user_id:int,
        db:AsyncSession,
        top_k: int,
        document_ids:list[str] | None=None,
):
    initial_state:TextbookRetrievalState={
        "question":question,
        "user_id":user_id,
        "document_ids":document_ids,
        "top_k":top_k,
        "results":[],
        "degraded":False,
    }
    final_state = await compiled_graph.ainvoke(initial_state, config={"configurable": {"db": db}})

    if not final_state["degraded"]:
        #首次检索成功，直接返回chunk列表
        return final_state["results"]
        #
    if final_state["results"]:
        #首次检索失败，但降级成功
        return {
            "success": True,
            "degraded": True,
            "note": (
                "首次检索无结果，已放宽检索条件 "
                "(top_k 翻倍、相似度阈值降至 0.15) 后得到以下结果。"
            ),
            "results": final_state["results"],
        }

    return {
        "success": True,
        "degraded": True,
        "results": [],
        "note": (
            "已尝试放宽检索条件，教材中仍没有检索到相关内容。"
            "请明确告诉用户当前上传的教材中没有相关内容，不要编造教材来源。"
        ),
    }











