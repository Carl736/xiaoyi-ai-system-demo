from typing import Optional, List
import json
import logging
import time
from sqlalchemy.ext.asyncio import AsyncSession
from app.service.agent_tool import (
    TOOLS,
    execute_tool_call_batch,
    validate_tool_call_batch,
)
from app.service.agent_roles import get_agent_role_config

from app.service.agent_role_runtime import (
    resolve_agent_role,
    get_role_tools,
    mark_unavailable_tool_calls,
)
import asyncio
from openai import APITimeoutError,APIError
from app.service.agent_user_context import (
    AgentUserContext,
    build_agent_messages,
    prepare_agent_user_context,
)
from app.core.llm_client import (
    get_llm_client,
    iter_llm_stream_with_timeout,
    LLM_RESPONSE_TIMEOUT_SECONDS,
)
from app.core.model_registry import get_model_config
from app.service.model_router import select_model_route
from app.core.answer_style import CLAUDE_STYLE_PROMPT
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
2. 如果多个子问题都需要工具、彼此又不依赖，尽量在同一次模型响应中发出多个工具调用，不要每完成一个子问题就重新请求模型。
3. 如果后一个子问题必须依赖前一个工具的结果，再进入下一轮调用。
4. 收到本轮全部工具结果后，检查是否覆盖了所有子问题；结果不足或工具失败时，要明确说明。
5. 已经获得相同工具、相同参数的结果时，优先复用，不要重复调用。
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


# Agent 流式执行（SSE 用）
# ============================================================

async def run_agent_stream(
    question: str,
    user_id: int,
    db: AsyncSession,
    document_ids: Optional[List[str]] = None,
    max_iteration: int = 5,
    temperature: float = 0.7,
    agent_role:str="general",
    task_question: Optional[str] = None,
    has_dependency_results: bool = False,
    complexity: Optional[str] = None,
    user_context: AgentUserContext | None = None,
):
    """
    Agent 流式执行：LLM 调用开 stream=True，token 级 yield。

    yield 的事件（dict，前端按 type 分发渲染）：
    - {"type": "token", "content": "..."}
        最终答案的一个文本片段。工具调用轮的 content 通常为空，
        所以正常情况下只有回答轮会 yield token。
    - {"type": "tool_call", "tool": "textbook_search"}
        开始执行工具，前端可渲染"正在检索教材…"。
    - {"type": "done", "answer": "...", "iterations_used": N,
       "tool_calls": [...], "truncated": False}
        整轮结束，带完整答案和统计。
    """
    context_started = time.perf_counter()

    if user_context is None:
        user_context = await prepare_agent_user_context(user_id=user_id, db=db)
    #确定当前任务的角色是 calculator、general还是等等
    routing_question = task_question or question

    effective_role = resolve_agent_role(
        agent_role=agent_role,
        question=routing_question,
        document_ids=document_ids,
        has_dependency_results=has_dependency_results,
    )

    reuse_dependency_results = (
            effective_role == "explainer"
            and has_dependency_results
    )

    logger.info(
        "手写 Agent 角色选择 user_id=%s "
        "requested_role=%s effective_role=%s",
        user_id,
        agent_role,
        effective_role,
    )

    #找到角色对应配置：返回的是general：｛。。。。｝
    role_config = get_agent_role_config(effective_role)
    #返回当前角色能够调用的工具列表
    role_tools = get_role_tools(effective_role)

    role_prompt = (
            SYSTEM_PROMPT
            + "\n\n当前任务角色："
            + role_config["description"]
            + "\n"
            + role_config["prompt"]
            + "\n本轮仅使用提供给你的工具。"
    )

    messages = build_agent_messages(user_context, role_prompt, question)

    logger.info(
        "Agent 上下文准备耗时 user_id=%s history_count=%s "
        "memory_count=%s prompt_messages=%s elapsed_ms=%.1f",
        user_id,
        user_context.history_count,
        len(user_context.long_term_memories),
        len(messages),
        (time.perf_counter() - context_started) * 1000,
    )

    iterations_used = 0
    tool_calls_made = []
    completed_tool_names=[]
    truncated = False

    seen_tool_calls=set()

    for iteration in range(max_iteration):

        iterations_used = iteration + 1

        print(
            f"\n========== Agent 第 {iteration + 1} 轮（流式） =========="
        )

        # 流式调用：DeepSeek 一个 token 一个 token 地吐，
        # 不用等整句生成完。await 拿到的是一个异步迭代器，
        # 后面的 async for 逐个取 token。
        #await 在这里是"挂起等 DeepSeek 接通直播"，拿到手的 stream 是一个异步迭代器——可以理解为"直播信号源"，后面用 async for 一段段取。
        tool_options = {}

        #没工具的时候 tool_options是空字典，请求会省略工具参数
        if role_tools:
            tool_options = {
                "tools": role_tools,
                "tool_choice": "auto",
            }

        model_route = select_model_route(
            agent_role=effective_role,
            complexity=complexity or (
                "complex" if has_dependency_results else None
            ),
        )

        model_config = get_model_config(model_route.model_id)
        model_client = get_llm_client(model_route.model_id)

        logger.info(
            "Agent 模型路由 user_id=%s role=%s profile=%s "
            "model_id=%s reason=%s",
            user_id,
            effective_role,
            model_route.profile,
            model_route.model_id,
            model_route.reason,
        )

        stream_request = model_client.chat.completions.create(
            model=model_config.model_name,
            messages=messages,
            temperature=temperature,
            stream=True,
            **tool_options,
        )

        # ---- 拼凑本轮的完整响应 ----
        # 流式返回的是碎片（delta），要自己拼成完整 message。
        # 两种碎片：content（文本） 和 tool_calls（工具调用，
        # 按 index 分片到达，name/arguments 可能分好几个 chunk）。
        content_parts = []
        # tc_acc: {index: {"id":..., "name":..., "arguments": "..."}}
        tc_acc = {}#用于收集工具调用碎片
        try:
            async for chunk in iter_llm_stream_with_timeout(
                stream_request,
                timeout_seconds=LLM_RESPONSE_TIMEOUT_SECONDS,
                operation="handwritten_agent",
                round_number=iterations_used,
            ):
                delta = chunk.choices[0].delta

                if delta.content:
                    content_parts.append(delta.content)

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
                "Agent 模型流超时 user_id=%s round=%s timeout_seconds=%s",
                user_id,
                iterations_used,
                LLM_RESPONSE_TIMEOUT_SECONDS,
            )
            yield {
                "type": "done",
                "answer": (
                    f"模型响应超过 {LLM_RESPONSE_TIMEOUT_SECONDS:g} 秒仍未完成，"
                    "请稍后重试。"
                ),
                "iterations_used": iterations_used,
                "tool_calls": tool_calls_made,
                "truncated": True,
            }
            return
        except APIError as error:
            logger.exception(
                "Agent 模型请求失败 user_id=%s round=%s error_type=%s",
                user_id,
                iterations_used,
                type(error).__name__,
            )
            yield {
                "type": "done",
                "answer": "模型服务暂时不可用，请稍后重试。",
                "iterations_used": iterations_used,
                "tool_calls": tool_calls_made,
                "truncated": True,
            }
            return

        full_content = "".join(content_parts)

        # ---- 工具轮：把累积的分片转成标准 tool_call 格式 ----
        # 标准格式（与非流式一致）：
        # [{"id":..., "type":"function",
        #   "function":{"name":..., "arguments":...}}]
        # 只有转成这个格式，execute_tool_resilient 和
        # messages.append 才能复用，不用重写。
        tool_calls_this_round = []#构造标准工具调用列表
        for idx in sorted(tc_acc.keys()):#按工具调用索引排序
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

        if not tool_calls_this_round:
            validation = validate_tool_call_batch(
                question=routing_question,
                document_ids=document_ids,
                tool_calls=[],
                completed_tool_names=completed_tool_names,
                reuse_dependency_results=reuse_dependency_results,
            )
            missing_tool_names = validation["missing_required_tool_names"]

            if missing_tool_names:
                messages.append({
                    "role": "system",
                    "content": (
                        "本轮遗漏了必需工具："
                        + ", ".join(missing_tool_names)
                        + "。请先调用这些工具，拿到结果后再回答。"
                    ),
                })
                continue

            for token_content in content_parts:
                yield {
                    "type": "token",
                    "content": token_content,
                }

            yield {
                "type": "done",
                "answer": full_content,
                "iterations_used": iterations_used,
                "tool_calls": tool_calls_made,
                "truncated": False,
            }
            return

        try:
            batch_validation=validate_tool_call_batch(
                question=routing_question,
                document_ids=document_ids,
                tool_calls=tool_calls_this_round,
                completed_tool_names=completed_tool_names,
                reuse_dependency_results=reuse_dependency_results,
            )
        except ValueError as error:
            messages.append({
                "role":"system",
                "content":(
                    f"工具调用批次校验失败：{error}"
                    "本轮没有执行任何工具，请重新规划完整的工具调用批次"
            )
            })
            continue
        #先保存已整理好的调用
        prepared_calls = batch_validation["prepared_calls"]
        missing_tool_names = batch_validation["missing_required_tool_names"]
        #标记不属于当前角色的工具调用
        mark_unavailable_tool_calls(
            prepared_calls=prepared_calls,
            agent_role=effective_role,
        )

        logger.info(
            "Agent 工具批次 user_id=%s round=%d tool_count=%d tools=%s",
            user_id,
            iterations_used,
            len(tool_calls_this_round),
            [call["tool_name"] or "unknown" for call in prepared_calls],
        )
        # 把本轮 assistant 消息拼回去（dict 形式，API 接受），
        # 否则下一轮 LLM 不知道上一轮调了什么工具。
        messages.append(
            {
                "role": "assistant",
                "content": full_content or None,
                "tool_calls": tool_calls_this_round,
            }
        )

        #先登记本轮调用并通知前端
        for prepared_call in prepared_calls:
            tool_name = prepared_call["tool_name"] or "unknown"
            tool_calls_made.append(tool_name)

            yield {
                "type": "tool_call",
                "tool": tool_name,
            }

        #交给批量执行函数
        batch_results=await execute_tool_call_batch(
            prepared_calls=prepared_calls,
            user_id=user_id,
            document_ids=document_ids,
            seen_tool_calls=seen_tool_calls,
        )

        for batch_result in batch_results:
            tool_name=batch_result["tool_name"]
            tool_call_id = batch_result["tool_call_id"]
            tool_result=batch_result["result"]

            tool_failed=(
                isinstance(tool_result,dict)
                and tool_result.get("success") is False
            )

            if not tool_failed and tool_name not in completed_tool_names:
                completed_tool_names.append(tool_name)
            messages.append(
                {
                    "role":"tool",
                    "tool_call_id":tool_call_id,
                    "content":json.dumps(tool_result,ensure_ascii=False)
                }
            )
        if missing_tool_names:
            messages.append({
                "role": "system",
                "content": (
                    "本轮已执行可执行的工具调用，但仍缺少必需工具："
                    + ", ".join(missing_tool_names)
                    + "。下一轮请补齐这些工具，拿到结果后再回答。"
                ),
            })



    # ---- 被 max_iteration 截断 ----
    truncated = True

    yield {
        "type": "done",
        "answer": (
            "抱歉，处理这个问题时调用工具次数过多，"
            "暂时无法生成完整答案。请把问题拆小，或告诉我优先处理哪一部分。"
        ),
        "iterations_used": iterations_used,
        "tool_calls": tool_calls_made,
        "truncated": truncated,
    }


async def collect_agent_stream(
    question: str,
    user_id: int,
    db: AsyncSession,
    document_ids: Optional[List[str]] = None,
    max_iteration: int = 5,
    temperature: float = 0.7,
    agent_role:str = "general",
    task_question: Optional[str] = None,
    has_dependency_results: bool = False,
    complexity: Optional[str] = None,
    user_context: AgentUserContext | None = None,
):
    """消费 run_agent_stream，返回最终 done 事件。"""
    result = None

    async for event in run_agent_stream(
        question=question,
        user_id=user_id,
        db=db,
        document_ids=document_ids,
        max_iteration=max_iteration,
        temperature=temperature,
        agent_role=agent_role,
        task_question=task_question,
        has_dependency_results=has_dependency_results,
        complexity=complexity,
        user_context=user_context,
    ):
        if event.get("type") == "done":
            result = event

    if result is None:
        raise RuntimeError("Agent 流式执行未返回 done 事件")

    return {
        "answer": result["answer"],
        "iterations_used": result["iterations_used"],
        "tool_calls": result["tool_calls"],
        "truncated": result["truncated"],
    }
