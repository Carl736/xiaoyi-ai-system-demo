#把该文件想象成一张流程图的施工文件，最终放置四类东西
#State定义：数据说明书
#节点函数：真正干活的函数。组装上下文、调用模型、执行工具、收尾。他们读State,做完工作返回更新
#路由判断：判断下一步去哪，例如模型有没有请求工具、轮数是否到达上限
#图的连接和编译：把节点按边连接起来，形成可运行的流程



#!!!!!!!!
#Langgraph节点的作用是做一段工作并返回State更新
from typing import TypedDict,Annotated,Dict,Any,Optional,List
from sqlalchemy.ext.asyncio import AsyncSession
from operator import add
import asyncio
import json
import time
from openai import APITimeoutError, APIError
from app.core.llm_client import (
    client,
    iter_llm_stream_with_timeout,
    LLM_RESPONSE_TIMEOUT_SECONDS,
)
from app.core.answer_style import CLAUDE_STYLE_PROMPT
from app.service.agent_roles import get_agent_role_config
from app.service.agent_role_runtime import (
    resolve_agent_role,
    get_role_tools,
    mark_unavailable_tool_calls,
)
from app.service.agent_tool import (
    execute_tool_call_batch,
    execute_tool_resilient,
    prepare_tool_call_batch,
    validate_tool_call_batch,
)
from app.service.memory_service import get_chat_history,get_user_memories,select_history_with_budget,summary_process,get_recent_summary,create_or_update_summary
import logging
from langgraph.graph import StateGraph,START,END
from langgraph.config import get_stream_writer
from langchain_core.runnables import RunnableConfig
from app.service.textbook_retrieval_graph import run_textbook_retrieval
logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """
你是“Yilume”，一个智能教学助手。

你可以使用以下工具：

1. textbook_search
用于搜索用户上传的教材知识库。

如果用户的问题涉及：
- 教材内容
- 教材知识点
- 教材例题
- 教材章节
- 按照教材的方法回答
- 用户明确要求根据教材、课本、书本回答

应优先使用 textbook_search。

2. calculator
用于进行精确数学计算。

如果用户要求进行数学计算，
应优先使用 calculator，
不要自己进行复杂计算。

3. list_user_textbooks
列出当前登录用户自己的教材和处理状态；用户问上传了哪些教材、教材列表时使用。

4. get_textbook_info
查看当前用户有权访问的教材元信息，例如页数、chunk 数和处理状态。请求只选了一本教材时可以省略 document_id。

5. get_textbook_pages
按 PDF 页码批量读取数据库中保存的教材原文 chunk，用于核对原文和引用。pages 使用页码列表；只核对一页时也传单元素列表。请求只选了一本教材时可以省略 document_id。

## 工具调用铁律（必须遵守）

1. 普通教材知识、例题或解题方法问题，必须先调用 textbook_search 获取教材依据。
   例外：用户明确指定一个或多个 PDF 页码，并且只要求读取、核对、概括、解释或说明这些页面时，
   必须把全部指定页码放进一次 get_textbook_pages 调用。
   这种情况下，即使请求提供了 document_ids，也不要额外调用 textbook_search。
   只有用户还要求查询指定页码以外的教材内容时，才调用 textbook_search。

2. 用户要求数学计算时，必须调用 calculator；即使可以心算，也要以工具结果为准。

3. 只有问题不涉及教材内容、也不需要数学计算时，才可以直接回答。

4. 教材清单问题调用 list_user_textbooks；教材状态或统计问题调用 get_textbook_info。
   明确指定页码并只处理这些页面时，使用一次 get_textbook_pages。
   需要查询指定页码以外的教材内容时，使用 textbook_search。
   不能猜测 document_id；只能使用用户提供的值或之前工具返回的值。

如果问题不需要工具，可以直接回答。

## 多步骤任务处理

1. 用户提出多个明确子问题时，逐项检查每个子问题是否完成。
2. 如果多个子问题需要的工具彼此独立，尽量在同一次模型响应中发出这些调用。
3. 如果后一个子问题必须依赖前一个工具结果，再进入下一轮。
4. 收齐本轮工具结果后检查是否覆盖所有子问题；结果不足或工具失败时要明确说明。
5. 已经获得相同工具、相同参数的结果时优先复用，不要原样重复调用。
6. 普通教材问题（用户没有指定目标页码）先调用一次 textbook_search；
   用户指定具体页码且只问这些页面时，直接把所有页码合并到一次 get_textbook_pages 调用；
   如果先通过 textbook_search 找到了页码，再核对原文时，也把所有页码合并到一次 get_textbook_pages 调用。
回答教材问题时：

1. 优先依据 textbook_search 返回的教材内容回答。

2. 如果 textbook_search 返回了教材内容：
   - 可以引用这些内容进行回答
   - 尽可能指出对应教材名称和页码
   - 不要把教材没有出现的内容说成教材原文或教材结论

3. 如果教材内容不足：
   - 明确告诉用户教材检索结果不足
   - 可以使用通用知识补充
   - 明确区分“教材依据”和“补充说明”

4. 如果教材检索不到相关内容：
   - 明确告诉用户“当前上传教材中没有检索到相关内容”
   - 不要编造教材来源

5. 不要虚构教材页码、章节或书名。

回答计算问题时：
- 优先使用 calculator
- 根据 calculator 返回的结果回答
- 不要自行编造计算结果。

回答计算问题时：
- 优先使用 calculator
- 根据 calculator 返回的结果回答用户

你可以参考之前的对话上下文。

如果用户使用：
“它”
“这个”
“刚才那个”
“前面说的”
等指代，请结合历史对话判断用户具体指的是什么。
"""

SYSTEM_PROMPT += "\n\n" + CLAUDE_STYLE_PROMPT




#共享的数据，State类本质只是声明工作单上有那些栏位，不会自己查数据库，调用模型或决定流程
#节点执行工作函数，边负责决定节点间怎么走
class State(TypedDict):
    #输入
    question:str
    user_id:int
    document_ids:list[str]|None
    agent_role:str
    task_question:str
    reuse_dependency_results:bool
    max_iteration:int
    temperature:float

    #图运行数据
    messages:Annotated[list[dict],add]#节点更新message的时候只返回新增加的消息，不重复交,里面交代类型和更新规则
    iterations_used:int
    pending_tool_calls:list[dict]#tc_acc整理得到的toll_calls_this_round
    tool_calls_made:list[str]
    completed_tool_names:list[str]
    missing_required_tool_names:list[str]
    tool_batch_error:str
    seen_tool_calls:set[str]
    truncated:bool
    answer:str
    full_content:str



#上下文准备节点
async def assemble_context(
        state:State,
        config:RunnableConfig,
):
    context_started = time.perf_counter()
    # ---- 获取历史并拼接 messages ----
    # （重复代码的权衡：抽成公共函数是大重构，先接受重复，
    #  注释标明，未来可抽成 _build_messages()。）
    db=config["configurable"]["db"]
    history = await get_chat_history(
        user_id=state["user_id"],
        db=db,
        limit=6,
    )
    memories = await get_user_memories(
        user_id=state["user_id"],
        db=db,
        limit=20  # 防止长期记忆无限膨胀
    )

    role_config = get_agent_role_config(state["agent_role"])
    role_prompt = (
        SYSTEM_PROMPT
        + "\n\n当前任务角色："
        + role_config["description"]
        + "\n"
        + role_config["prompt"]
        + "\n本轮仅使用提供给你的工具。没有可用工具时，结合已有信息回答。"
    )
    messages = [
        {
            "role": "system",
            "content": role_prompt,
        }
    ]

    # 将长期记忆拼入上下文
    if memories:
        memory_text = "\n".join(
            memory.content
            for memory in memories
        )
        logger.debug(
            "已加载用户长期记忆 user_id=%s memory_count=%d",
            state["user_id"],
            len(memories),
        )
        messages.append(
            {
                "role": "system",
                "content": (
                        "以下是关于当前用户的长期记忆：\n"
                        + memory_text
                ),
            }
        )

    cut_history, save_history = select_history_with_budget(history=history)
    summary_record = None
    summary_read_failed = False
    try:
        async with db.begin_nested():
            summary_record = await get_recent_summary(user_id=state["user_id"], db=db)
    except Exception:
        summary_read_failed = True
        summary_record = None
        logger.warning(
            "读取摘要失败 user_id=%s",
            state["user_id"],
            exc_info=True
        )

    previous_summary = None
    covered_id = None
    cut_sum = []
    if summary_record is None:
        for cut_his in cut_history:
            cut_sum.append(cut_his)

    elif summary_record is not None:
        previous_summary = summary_record.content  # 取出旧摘要
        covered_id = summary_record.covered_through_chat_id  # 取出覆盖id

        for cut_his in cut_history:
            if summary_record.covered_through_chat_id is None or cut_his.id > covered_id:
                cut_sum.append(cut_his)

    if cut_sum and not summary_read_failed:
        # 该条件防止程序误把“读取摘要失败（见164行）”当做“用户还没摘要”
        logger.info(
            "开始生成短期摘要user_id=%s dropped_rounds=%d",
            state["user_id"],
            len(cut_sum),
        )
        try:
            result = await summary_process(previous_summary, cut_sum)

            async with db.begin_nested():
                # 在当期那数据库事务里开一个保存点（savepoint），给这次事务写入设一个局部回滚点
                # 如果失败except接住异常，result改为pre。。。程序同样记录warning并记录旧摘要
                await create_or_update_summary(
                    user_id=state["user_id"],
                    content=result,
                    covered_through_chat_id=max(cut.id for cut in cut_sum),
                    db=db
                )
        except Exception:
            logger.warning(
                "短期摘要失败，回退到旧摘要或纯截断 user_id=%s",
                state["user_id"],
                exc_info=True,  # 把异常类型，错误信息和traceback一起写进日志
            )
            result = previous_summary
    else:
        result = previous_summary

    if result:
        messages.append(
            {
                "role": "system",
                "content": "以下是该用户的短期摘要\n" + result
            }
        )

    if cut_history:
        logger.info(
            "短期历史触发预算截断 user_id=%s budget_estimated_chars=%d kept_rounds=%d dropped_rounds=%d",
            state["user_id"],
            3000,
            len(save_history),
            len(cut_history),
        )
    else:
        logger.debug(
            "短期历史未触发预算截断 user_id=%s kept_rounds=%d",
            state["user_id"],
            len(save_history),
        )

    for item in save_history:
        messages.append(
            {
                "role": "user",
                "content": item.question,
            }
        )
        messages.append(
            {
                "role": "assistant",
                "content": item.answer,
            }
        )

    messages.append(
        {
            "role": "user",
            "content": state["question"],
        }
    )
    logger.info(
        "LangGraph 上下文准备耗时 user_id=%s history_count=%s "
        "memory_count=%s prompt_messages=%s elapsed_ms=%.1f",
        state["user_id"],
        len(history),
        len(memories),
        len(messages),
        (time.perf_counter() - context_started) * 1000,
    )
    return {
        "messages":messages
    }

#模型节点:完成一轮模型调用，不负责整个Agent循环
#收集响应，把结果交回State
#State不被直接修改，通过返回字典更新
async def call_model(
        state:State
):
    my_stream_writer=get_stream_writer()
    iterations_used=state["iterations_used"]+1
    # 流式调用：DeepSeek 一个 token 一个 token 地吐，
    # 不用等整句生成完。await 拿到的是一个异步迭代器，
    # 后面的 async for 逐个取 token。
    # await 在这里是"挂起等 DeepSeek 接通直播"，拿到手的 stream 是一个异步迭代器——可以理解为"直播信号源"，后面用 async for 一段段取。
    role_tools = get_role_tools(state["agent_role"])
    tool_options = {}
    if role_tools:
        tool_options = {"tools": role_tools, "tool_choice": "auto"}

    stream_request = client.chat.completions.create(
        model="deepseek-chat",
        messages=state["messages"],
        temperature=state["temperature"],
        stream=True,  # True的意思一个一个碎片返回
        **tool_options,
    )

    # ---- 拼凑本轮的完整响应 ----
    # 流式返回的是碎片（delta），要自己拼成完整 message。
    # 两种碎片：content（文本） 和 tool_calls（工具调用，
    # 按 index 分片到达，name/arguments 可能分好几个 chunk）。
    content_parts = []
    # tc_acc: {index: {"id":..., "name":..., "arguments": "..."}}
    tc_acc = {}  # 用于收集工具调用碎片

    try:
        async for chunk in iter_llm_stream_with_timeout(
            stream_request,
            timeout_seconds=LLM_RESPONSE_TIMEOUT_SECONDS,
            operation="langgraph_agent",
            round_number=iterations_used,
        ):
            # chunk 是完整的响应包，delta 是这一包新增的内容。
            delta = chunk.choices[0].delta

            if delta.content:
                content_parts.append(delta.content)
                my_stream_writer({
                    "type": "token",
                    "content": delta.content,
                })

            if delta.tool_calls:
                for tc_delta in delta.tool_calls:
                    acc = tc_acc.setdefault(
                        tc_delta.index,
                        {"id": "", "name": "", "arguments": ""},
                    )
                    if tc_delta.id:
                        acc["id"] = tc_delta.id
                    if tc_delta.function:
                        if tc_delta.function.name:
                            acc["name"] = tc_delta.function.name
                        if tc_delta.function.arguments:
                            acc["arguments"] += tc_delta.function.arguments
    except (asyncio.TimeoutError, APITimeoutError):
        logger.warning(
            "LangGraph 模型流超时 user_id=%s round=%s timeout_seconds=%s",
            state["user_id"],
            iterations_used,
            LLM_RESPONSE_TIMEOUT_SECONDS,
        )
        return {
            "iterations_used": iterations_used,
            "answer": (
                f"模型响应超过 {LLM_RESPONSE_TIMEOUT_SECONDS:g} 秒仍未完成，"
                "请稍后重试。"
            ),
            "pending_tool_calls": [],
            "missing_required_tool_names": [],
            "tool_batch_error": "",
            "full_content": "",
            "truncated": True,
        }
    except APIError as error:
        logger.exception(
            "LangGraph 模型请求失败 user_id=%s round=%s error_type=%s",
            state["user_id"],
            iterations_used,
            type(error).__name__,
        )
        return {
            "iterations_used": iterations_used,
            "answer": "模型服务暂时不可用，请稍后重试。",
            "pending_tool_calls": [],
            "missing_required_tool_names": [],
            "tool_batch_error": "",
            "full_content": "",
            "truncated": True,
        }

    full_content = "".join(content_parts)  # 将之前的文本碎片拼成完整的字符串

    # ---- 把模型本轮工具调用整理成标准格式 ----
    tool_calls_this_round = []  # 构造标准工具调用列表
    for idx in sorted(tc_acc.keys()):  # 按工具调用索引排序
        acc = tc_acc[idx]
        tool_calls_this_round.append(
            {
                "id": acc["id"],
                "type": "function",
                "function": {
                    "name": acc["name"],
                    "arguments": acc["arguments"],
                },
            }
        )

    # 在任何工具执行前，先校验本轮的整个调用批次。
    try:
        batch_validation = validate_tool_call_batch(
            question=state.get("task_question", state["question"]),
            document_ids=state["document_ids"],
            tool_calls=tool_calls_this_round,
            completed_tool_names=state["completed_tool_names"],
            reuse_dependency_results=state.get("reuse_dependency_results", False),
        )
    except ValueError as error:
        return {
            "iterations_used": iterations_used,
            "answer": "",
            "pending_tool_calls": [],
            "full_content": "",
            "missing_required_tool_names": [],
            "tool_batch_error": str(error),
            "messages": [{
                "role": "system",
                "content": (
                    f"工具调用批次校验失败：{error}。"
                    "本轮没有执行任何工具，请重新规划完整的工具调用批次。"
                ),
            }],
        }

    missing_tool_names = batch_validation["missing_required_tool_names"]
    if missing_tool_names and not tool_calls_this_round:
        return {
            "iterations_used": iterations_used,
            "answer": "",
            "pending_tool_calls": [],
            "full_content": "",
            "missing_required_tool_names": missing_tool_names,
            "tool_batch_error": "",
            "messages": [{
                "role": "system",
                "content": (
                    "工具调用批次缺少必需工具："
                    + ", ".join(missing_tool_names)
                    + "。本轮没有执行任何工具，请补齐后再回答。"
                ),
            }],
        }

    if tool_calls_this_round:
        return {
            "iterations_used": iterations_used,
            "pending_tool_calls": tool_calls_this_round,
            "full_content": full_content,
            "missing_required_tool_names": missing_tool_names,
            "tool_batch_error": "",
        }

    # 没有必需工具遗漏时，才把最终答案流式交给用户。
    for token_content in content_parts:
        my_stream_writer({
            "type": "token",
            "content": token_content,
        })

    return {
        "iterations_used": iterations_used,
        "answer": full_content,
        "pending_tool_calls": [],
        "missing_required_tool_names": [],
        "tool_batch_error": "",
    }


# LangGraph 的教材检索继续走项目原有检索图，其余工具走公共兜底执行器。
async def execute_graph_tool(
        tool_name: str,
        arguments: Dict[str, Any],
        user_id: int,
        db: AsyncSession,
        document_ids: Optional[List[str]],
):
    if tool_name == "textbook_search":
        return await run_textbook_retrieval(
            question=arguments["question"],
            user_id=user_id,
            db=db,
            top_k=arguments.get("top_k", 3),
            document_ids=document_ids,
        )

    return await execute_tool_resilient(
        tool_name=tool_name,
        arguments=arguments,
        user_id=user_id,
        db=db,
        document_ids=document_ids,
    )


# 工具节点：先登记调用、并发执行批次，再按原 tool_call_id 回填结果。
async def execute_tools(
        state: State,
        config: RunnableConfig,
):
    tool_calls_made = list(state["tool_calls_made"])
    completed_tool_names = list(state["completed_tool_names"])
    seen_tool_calls = set(state["seen_tool_calls"])
    messages = []
    my_stream_writer = get_stream_writer()
    tool_calls_this_round = state["pending_tool_calls"]
    prepared_calls = prepare_tool_call_batch(tool_calls_this_round)
    mark_unavailable_tool_calls(
        prepared_calls=prepared_calls,
        agent_role=state["agent_role"],
    )

    # 先把模型发出的整批调用消息记入对话，后面每个 call_id 都要有对应结果。
    messages.append({
        "role": "assistant",
        "content": state["full_content"] or None,
        "tool_calls": tool_calls_this_round,
    })

    for prepared_call in prepared_calls:
        tool_name = prepared_call["tool_name"] or "unknown"
        tool_calls_made.append(tool_name)
        my_stream_writer({
            "type": "tool_call",
            "tool": tool_name,
        })

    batch_results = await execute_tool_call_batch(
        prepared_calls=prepared_calls,
        user_id=state["user_id"],
        document_ids=state["document_ids"],
        seen_tool_calls=seen_tool_calls,
        tool_runner=execute_graph_tool,
    )

    for batch_result in batch_results:
        tool_name = batch_result["tool_name"]
        tool_result = batch_result["result"]
        tool_failed = (
            isinstance(tool_result, dict)
            and tool_result.get("success") is False
        )

        if not tool_failed and tool_name not in completed_tool_names:
            completed_tool_names.append(tool_name)

        messages.append({
            "role": "tool",
            "tool_call_id": batch_result["tool_call_id"],
            "content": json.dumps(tool_result, ensure_ascii=False),
        })

    missing_tool_names = state["missing_required_tool_names"]
    if missing_tool_names:
        messages.append({
            "role": "system",
            "content": (
                "本轮已执行可执行的工具调用，但仍缺少必需工具："
                + ", ".join(missing_tool_names)
                + "。下一轮请补齐这些工具，拿到结果后再回答。"
            ),
        })

    return {
        "messages": messages,
        "tool_calls_made": tool_calls_made,
        "completed_tool_names": completed_tool_names,
        "seen_tool_calls": seen_tool_calls,
        "missing_required_tool_names": [],
    }


#模型后的路由：
def route_after_model(
        state:State
)->str:
    if state["tool_batch_error"]:
        if state["iterations_used"] >= state["max_iteration"]:
            return "finish_truncated"
        return "call_model"

    if state["pending_tool_calls"]:
        return "execute_tools"

    if state["missing_required_tool_names"]:
        if state["iterations_used"] >= state["max_iteration"]:
            return "finish_truncated"
        return "call_model"

    return "finish_answer"

#工具后的路由

def route_after_tools(
        state:State,
)->str:
    if state["iterations_used"] >= state["max_iteration"]:
        return "finish_truncated"
    return "call_model"

#接收state，通过get_syream_writer发送一个done事件
async def finish_answer(
        state:State
):
    my_stream_writer=get_stream_writer()

    my_stream_writer(
        {
            "type":"done",
            "answer":state["answer"],
            "iterations_used":state["iterations_used"],
            "tool_calls":state["tool_calls_made"],
            "truncated": state["truncated"],
        }
    )

    return {}

#收尾节点
async def finish_truncated(
        state:State
):
    my_stream_writer=get_stream_writer()
    my_stream_writer(
        {
            "type":"done",
            "answer":(
                "抱歉，处理这个问题时调用工具次数过多，"
                "请重新描述问题。"
            ),
            "iterations_used":state["iterations_used"],
            "tool_calls":state["tool_calls_made"],
            "truncated":True
        }
    )
    return {
        "answer":(
                "抱歉，处理这个问题时调用工具次数过多，"
                "请重新描述问题。"
            ),
        "truncated":True
    }





#创建图的构造器
workflow=StateGraph(State)

#登记节点
workflow.add_node("assemble_context",assemble_context)
workflow.add_node("call_model",call_model)
workflow.add_node("execute_tools",execute_tools)
workflow.add_node("finish_answer", finish_answer)
workflow.add_node("finish_truncated", finish_truncated)

#连接固定边:这几条边都是固定的，其他边需要条件判断方向
workflow.add_edge(START,"assemble_context")
workflow.add_edge("assemble_context","call_model")
workflow.add_edge("finish_answer",END)
workflow.add_edge("finish_truncated",END)

#连接条件边：
workflow.add_conditional_edges(
    "call_model",
    route_after_model,
    {
        "execute_tools":"execute_tools",
        "call_model":"call_model",
        "finish_answer":"finish_answer",
        "finish_truncated":"finish_truncated",
    },
)

workflow.add_conditional_edges(
    "execute_tools",
    route_after_tools,
    {
        "call_model":"call_model",
        "finish_truncated":"finish_truncated",
    },
)

#根据配置生成真正可运行的图
compiled_graph=workflow.compile()





#生成图的调用方，要有人把问题，用户身份和数据库会话加进去并读取图发出的事件
async def run_graph_stream(
        question:str,
        user_id:int,
        db:AsyncSession,
        document_ids:list[str] | None=None,
        agent_role:str="general",
        task_question:str | None=None,
        has_dependency_results:bool=False,
):
    routing_question = task_question or question
    effective_role = resolve_agent_role(
        agent_role=agent_role,
        question=routing_question,
        document_ids=document_ids,
        has_dependency_results=has_dependency_results,
    )
    reuse_dependency_results = (
        effective_role == "explainer" and has_dependency_results
    )
    logger.info(
        "LangGraph 角色选择 user_id=%s "
        "requested_role=%s effective_role=%s",
        user_id,
        agent_role,
        effective_role,
    )
    initial_state:State={
        "question":question,
        "user_id":user_id,
        "document_ids":document_ids,
        "agent_role":effective_role,
        "task_question":routing_question,
        "reuse_dependency_results":reuse_dependency_results,
        "max_iteration":5,
        "temperature":0.7,
        "messages":[],
        "iterations_used":0,
        "pending_tool_calls":[],
        "tool_calls_made": [],
        "completed_tool_names": [],
        "missing_required_tool_names": [],
        "tool_batch_error": "",
        "seen_tool_calls": set(),
        "truncated": False,
        "answer": "",
        "full_content": "",
    }

    #用async for接收事件，节点通过get_writer_stream发出的事件会逐个传到这里
    async for event in compiled_graph.astream(
            initial_state,
            config={"configurable": {"db": db}},
            stream_mode="custom",
    ):
        yield event#把事件继续交给run_graph_stream的调用方


async def consume_graph_events(
        question:str,
        user_id:int,
        db:AsyncSession,
):
    async for event in run_graph_stream(question,user_id,db):
        if event.get("type")=="token":
            print(event.get("content"))

        elif event.get("type")=="tool_call":
            print(event.get("tool"))

        elif event.get("type")=="done":
            print(event.get("answer"))
