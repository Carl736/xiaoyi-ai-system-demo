import asyncio
import re
from typing import Dict, Any, Optional, List,Callable
from app.service.textbook_tool import (
    get_textbook_info,
    get_textbook_pages,
    list_user_textbooks,
    textbook_search,
    SIMILARITY_THRESHOLD,
)
from sqlalchemy.ext.asyncio import AsyncSession
from app.service.calculator_tool import calculator
import json
from app.db.database import AsyncSessionLocal
import logging
import time

logger=logging.getLogger(__name__)
# ============================================================
# Tool Definitions
# ============================================================

TOOLS = [

    # ========================================================
    # Tool 1：教材搜索
    # ========================================================

    {
        "type": "function",

        "function": {
            "name": "textbook_search",

            "description": (
                "搜索用户上传的教材，用于回答教材相关问题。"
                "当用户询问教材内容、知识点、例题、章节、"
                "教材中的解题方法，或者明确要求根据教材回答时使用。"
            ),

            "parameters": {
                "type": "object",

                "properties": {

                    "question": {
                        "type": "string",
                        "description": "需要搜索的教材问题"
                    },

                    "top_k": {
                        "type": "integer",
                        "description": "返回的教材片段数量",
                        "default": 3
                    }
                },

                "required": [
                    "question"
                ]
            }
        }
    },


    # ========================================================
    # Tool 2：计算器
    # ========================================================

    {
        "type": "function",

        "function": {
            "name": "calculator",

            "description": (
                "计算数学表达式，用于完成精确数学计算。"
                "例如：123*456、2**10、(3+5)*2。"
            ),

            "parameters": {
                "type": "object",

                "properties": {

                    "expression": {
                        "type": "string",
                        "description": (
                            "需要计算的数学表达式，"
                            "例如 123*456"
                        )
                    }
                },

                "required": [
                    "expression"
                ]
            }
        }
    },

    {
        "type": "function",
        "function": {
            "name": "list_user_textbooks",
            "description": "列出当前登录用户上传的教材及处理状态、页数和 chunk 数。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },

    {
        "type": "function",
        "function": {
            "name": "get_textbook_info",
            "description": "查看当前用户有权访问的教材元信息；当前请求只选择一本教材时可省略 document_id。",
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {
                        "type": "string",
                        "description": "教材 UUID；可从用户消息或之前的工具结果中取得。",
                    },
                },
                "required": [],
            },
        },
    },

    {
        "type": "function",
        "function": {
            "name": "get_textbook_pages",
            "description": (
                "一次读取指定教材的多个 PDF 页码原文，用于批量核对引用或页码。"
                "pages 必须是 1 到 10 个大于 0 的整数。"
                "当前请求只选择一本教材时可省略 document_id。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {
                        "type": "string",
                        "description": "教材 UUID；可从用户消息或之前的工具结果中取得。",
                    },
                    "pages": {
                        "type": "array",
                        "items": {
                            "type": "integer",
                        },
                        "description": "需要读取的 PDF 页码列表，最多 10 页。",
                    },
                    "limit_per_page": {
                        "type": "integer",
                        "description": "每页每本教材最多返回的 chunk 数，范围 1 到 10，默认 10。",
                    },
                },
                "required": ["pages"],
            },
        },
    },
]


PAGE_READ_INTENTS = (
    "原文",
    "核对",
    "读取",
    "阅读",
    "概括",
    "总结",
    "说明",
    "解释",
    "讲什么",
    "写什么",
    "内容",
    "查看",
    "看一下",
    "看下",
    "告诉我",
)

OUTSIDE_PAGE_SEARCH_INTENTS = (
    "其他页",
    "其他页面",
    "其他章节",
    "其他部分",
    "其他内容",
    "其他位置",
    "整本教材",
    "全书",
    "全文",
    "这些页以外",
    "指定页以外",
    "页之外",
)

#比如“读取第 13807 页和第 13809 页”会返回 True；“读取第 13807 页，再搜索其他章节的相关内容”会返回 False。
def is_page_only_lookup(question:str)->bool:
    """判断用户是否只要求处理明确指定的教材页"""
    normalized_question = re.sub(r"\s+", "", question.lower())
    has_explicit_page = re.search(
        r"第\d+页",
        normalized_question,
    ) is not None

    asks_about_page_content = any(
        phrase in normalized_question
        for phrase in PAGE_READ_INTENTS
    )

    asks_beyond_pages = any(
        phrase in normalized_question
        for phrase in OUTSIDE_PAGE_SEARCH_INTENTS
    )

    return (
            has_explicit_page
            and asks_about_page_content
            and not asks_beyond_pages
    )

#明确要求读取/核对具体页码时，后端要求get_textbook_search
#没有指定具体页码的普通教材问题。仍要求textbook_search
def get_required_tool_names(
    question: str,
    document_ids: Optional[List[str]],
    reuse_dependency_results: bool = False,#表示当前任务是否可以使用前置任务的结果
) -> List[str]:
    """根据问题和教材范围，列出本题必须调用的工具。"""

    required_tool_names = []
    normalized_question = re.sub(r"\s+", "", question.lower())

    calculation_phrases = (
        "计算一下",
        "请计算",
        "帮我算",
        "算一下",
        "算出",
        "求值",
        "结果是多少",
        "等于多少",
        "解方程",
        "求导",
        "求积分",
        "求极限",
        "求函数值",
        "化简表达式",
    )

    ask_for_calculation = any(
        phrase in normalized_question
        for phrase in calculation_phrases
    )

    has_arithmetic_expression = re.search(
        r"\d+(?:\.\d+)?(?:\+|-|\*|/|×|÷|\^)\d+(?:\.\d+)?",
        normalized_question,
    ) is not None

    is_calculation = ask_for_calculation or has_arithmetic_expression

    page_only_lookup = is_page_only_lookup(question)

    explicit_textbook_request = any(
        phrase in normalized_question
        for phrase in ("教材", "课本", "页码", "原文", "引用", "书中")
    )

    if page_only_lookup:
        required_tool_names.append("get_textbook_pages")
    elif document_ids and (not is_calculation or explicit_textbook_request):
        if not (
            reuse_dependency_results
            and not explicit_textbook_request
        ):
            required_tool_names.append("textbook_search")

    if is_calculation:
        required_tool_names.append("calculator")

    return required_tool_names

#对照必调工具清单，检查“之前已经完成的工具”加上“模型本轮计划调用的工具”，还缺哪些工具
#检查必须工具是否被漏掉
def get_missing_required_tool_names(
    required_tool_names: List[str],
    tool_calls: List[Dict[str, Any]],
    completed_tool_names: List[str],
) -> List[str]:
    """找出本轮和之前都还没有完成的必调工具。"""
    planned_tool_names = set()

    for tool_call in tool_calls:
        if not isinstance(tool_call, dict):
            continue

        function = tool_call.get("function")
        if not isinstance(function, dict):
            continue

        tool_name = function.get("name")
        if isinstance(tool_name, str):
            planned_tool_names.add(tool_name)

    available_tool_names = set(completed_tool_names) | planned_tool_names

    return [
        tool_name
        for tool_name in required_tool_names
        if tool_name not in available_tool_names
    ]

#检查单个工具的参数，拿着工具名去TOOLS里找对应定义，主要检查
#工具是否存在、参数是不是字典、必填参数有没有、有没有传入工具没声明的参数，参数类型是否正确
def validate_tool_arguments(tool_name, arguments):
    matched_tool=None

    #找到工具的定义
    for tool in TOOLS:
        if tool_name==tool["function"]["name"]:
            matched_tool=tool
            break
    if matched_tool is None:
        raise ValueError(
            f"未知工具：{tool_name}"
        )

    #工具必须是字典
    if not isinstance(arguments,dict):
        raise ValueError(
            f"工具参数必须是JSON对象"
        )

    #看缺不缺参数
    parameters=matched_tool["function"]["parameters"]
    required=parameters.get("required",[])
    for require in required:
        if require not in arguments:
            raise ValueError(
                f"{tool_name} 缺少必填参数 {require}"
            )

    #不允许模型偷偷添加没声明的参数
    properties=parameters.get("properties",{})
    type_mapping = {
        "string": str,
        "integer": int,
        "array": list,
    }
    for name, value in arguments.items():
        field_schema = properties.get(name)

        if field_schema is None:
            raise ValueError(
                f"参数{name}没在schema中"
                f"没有被工具{tool_name}声明"
            )

        expected_type_name = field_schema.get("type")
        expected_type = type_mapping.get(expected_type_name)

        if expected_type is None:
            continue

        if expected_type is int and isinstance(value,bool):
            raise ValueError(
                f"{tool_name} 参数 {name} 类型错误，"
                f"期望 {expected_type_name}，"
                f"实际 {type(value).__name__}"
            )

        if not isinstance(value, expected_type):
            raise ValueError(
                f"{tool_name} 参数 {name} 类型错误，"
                f"期望 {expected_type_name}，"
                f"实际 {type(value).__name__}"
            )


#先整理并检查整批工具调用，暂时不执行工具
#检查tool_calls是列表->检查调用数量没有超过10 ->逐条检查调用ID是否有效、是否重复
#->读取工具名和JSON参数->校验参数，把整理好的调用放进prepared_calls->循环结束后返回整批
def prepare_tool_call_batch(
    tool_calls: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """检验并校验一整批工具调用，暂时不执行工具:单条参数错误不拒绝整批"""
    if not isinstance(tool_calls,list):
        raise ValueError("工具调用批次必须是列表")

    if len(tool_calls) > MAX_TOOL_CALLS_PER_BATCH:
        raise ValueError(
            f"一批最多允许 {MAX_TOOL_CALLS_PER_BATCH} 个工具调用，"
            f"本批收到 {len(tool_calls)} 个"
        )

    prepared_calls=[]#放最终整理好的调用。
    seen_tool_call_ids=set()#记录已经见过的调用id，用来检查同一批有没有重复id

    for tool_call in tool_calls:
        #没有调用对象或有效ID时，无法把结果给对应调用，所以整批拒绝
        if not isinstance(tool_call,dict):
            raise ValueError("批次中的每个工具调用都必须是对象")

        tool_call_id=tool_call.get("id")
        if not isinstance(tool_call_id,str) or not tool_call_id:
            raise ValueError("工具调用缺少有效的 tool_call_id")

        if tool_call_id in seen_tool_call_ids:
            raise ValueError(f"工具调用ID重复：{tool_call_id}")
        seen_tool_call_ids.add(tool_call_id)

        function =tool_call.get("function")
        tool_name=""
        arguments={}
        validation_error=None

        #从这里开始，错误只记在当前调用上，继续检查同一批其它调用
        try:
            if not isinstance(function,dict):
                raise ValueError(f"工具调用{tool_call_id}缺少function")

            raw_tool_name=function.get("name")
            if not isinstance(raw_tool_name,str) or not raw_tool_name:
                raise ValueError("工具调用缺少有效的tool_name")

            tool_name=raw_tool_name

            raw_arguments = function.get("arguments", "{}")
            if not isinstance(raw_arguments,str):
                raise ValueError(f"工具{tool_name}的arguments必须是JSON字符")
            arguments = json.loads(raw_arguments or "{}")
            validate_tool_arguments(tool_name,arguments)

        except (ValueError, json.JSONDecodeError) as error:
            validation_error = str(error)

        prepared_calls.append({
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "validation_error": validation_error,
        })

    return prepared_calls

#把以上几种校验串起来
def validate_tool_call_batch(
    question: str,
    document_ids: Optional[List[str]],
    tool_calls: List[Dict[str, Any]],
    completed_tool_names: List[str],
    reuse_dependency_results: bool = False,
) -> Dict[str, Any]:
    """校验一批工具调用的参数，并检查必调工具是否齐全。"""
    required_tool_names = get_required_tool_names(
        question=question,
        document_ids=document_ids,
        reuse_dependency_results=reuse_dependency_results
    )

    prepared_calls = prepare_tool_call_batch(tool_calls)

    #后端兜底：即使模型没听提示/额外规划了textbook_search 执行器也会把它作为校验失败跳过，避免真的跑一次检索
    if is_page_only_lookup(question):
        for prepared_call in prepared_calls:
            if (
                prepared_call["tool_name"] == "textbook_search"
                and prepared_call["validation_error"] is None
            ):
                prepared_call["validation_error"] = (
                    "这是用户指定页码的直接读取请求，不要调用 textbook_search。"
                    "请把所有指定页码合并到一次 get_textbook_pages 调用。"
                )

    missing_required_tool_names = get_missing_required_tool_names(
        required_tool_names=required_tool_names,
        tool_calls=tool_calls,
        completed_tool_names=completed_tool_names,
    )

    return {
        "required_tool_names": required_tool_names,
        "prepared_calls": prepared_calls,
        "missing_required_tool_names": missing_required_tool_names,
    }

# ============================================================
# Tool Executor
# ============================================================

async def execute_tool(
    tool_name: str,
    arguments: Dict[str, Any],
    user_id: int,
    db: AsyncSession,
    threshold_override=None,
    document_ids: Optional[List[str]] = None,
):
    """
    Agent Tool 执行器。

    根据 Tool Name 将大模型的 Tool Call
    分发给对应的具体 Tool。
    """

    # ========================================================
    # textbook_search
    # ========================================================
    validate_tool_arguments(tool_name,arguments)




    if tool_name == "textbook_search":
        effective_threshold = (
            threshold_override
            if threshold_override is not None
            else SIMILARITY_THRESHOLD
        )
        return await textbook_search(
            question=arguments["question"],
            user_id=user_id,
            db=db,
            document_ids=document_ids,
            top_k=arguments.get("top_k", 3),
            threshold=effective_threshold
        )

    if tool_name == "list_user_textbooks":
        return await list_user_textbooks(user_id=user_id, db=db)

    if tool_name == "get_textbook_info":
        return await get_textbook_info(
            user_id=user_id,
            db=db,
            document_id=arguments.get("document_id"),
            allowed_document_ids=document_ids,
        )

    if tool_name == "get_textbook_pages":
        return await get_textbook_pages(
            pages=arguments["pages"],
            user_id=user_id,
            db=db,
            document_id=arguments.get("document_id"),
            allowed_document_ids=document_ids,
            limit_per_page=arguments.get("limit_per_page", 10),
        )


    # ========================================================
    # calculator
    # ========================================================

    if tool_name == "calculator":

        expression = arguments["expression"]

        return calculator(expression)


    # ========================================================
    # Unknown Tool
    # ========================================================

    raise ValueError(
        f"未知 Tool：{tool_name}"
    )

# ============================================================
# Tool 兜底层：重试 → 降级 → 明确失败
# ============================================================

# 值得重试的瞬时错误：DB 连接抖动、超时等基础设施问题。
# 业务错误（PermissionError / ValueError）不重试，直接抛给上层。
# 注意：工具"正常返回空结果"不是异常，不走重试，走下面的降级。
RETRYABLE_ERRORS = (
    TimeoutError,
    ConnectionError,
    OSError,
)

MAX_RETRIES = 2          # 最多重试 2 次（共 3 次尝试）
RETRY_BASE_DELAY = 1.0   # 退避基数（秒）：第 1 次等 1s，第 2 次等 2s

# 降级参数：放宽到什么程度目前是拍脑袋定的，
# 后续可以用 eval 对照（0.5 / 0.6 / 0.7）验证
DEGRADED_THRESHOLD = 0.15
MAX_PARALLEL_TOOL_CALLS=3#一批里最多同时跑三个工具，避免任务数量过多把PostgreSQL连接池一下占满
MAX_TOOL_CALLS_PER_BATCH = 10
TOOL_CALL_TIMEOUT_SECONDS = 30#每条工具调用最多等30s
TEXTBOOK_SEARCH_TIMEOUT_SECONDS = 90  # 教材检索可能等待 CPU 重排，单独给更长上限


async def _execute_with_retry(
    tool_name: str,
    arguments: Dict[str, Any],
    user_id: int,
    db: AsyncSession,
    document_ids: Optional[List[str]] = None,
    threshold_override=None
):
    """带指数退避重试的原始 tool 调用，只重试瞬时错误。"""
    last_exc = None

    for attempt in range(MAX_RETRIES + 1):
        try:
            return await execute_tool(
                tool_name=tool_name,
                arguments=arguments,
                user_id=user_id,
                db=db,
                document_ids=document_ids,
                threshold_override=threshold_override
            )
        except RETRYABLE_ERRORS as e:
            last_exc = e
            if attempt < MAX_RETRIES:
                await asyncio.sleep(
                    RETRY_BASE_DELAY * (2 ** attempt)
                )

    raise last_exc


async def execute_tool_resilient(
    tool_name: str,
    arguments: Dict[str, Any],
    user_id: int,
    db: AsyncSession,
    document_ids: Optional[List[str]] = None,
):
    """
    带兜底的 tool 执行，顺序是硬性的：

    1. 瞬时错误 → 指数退避重试（最多 2 次）
    2. textbook_search 正常返回空 → 降级：
        top_k 翻倍、阈值降到 0.15，再查一次
    3. 仍无结果 / 参数错误 → 返回明确标注的失败，
       让 LLM 按 system prompt 走 fallback
       （明确说"教材里没找到" + 通用知识补充并区分标注）
    """

    # ==========================================
    # 1. 带重试执行一次
    # ==========================================

    result = await _execute_with_retry(
        tool_name=tool_name,
        arguments=arguments,
        user_id=user_id,
        db=db,
        document_ids=document_ids,
    )

    # ==========================================
    # 2. textbook_search 返回空 → 降级
    # ==========================================

    if (
        tool_name == "textbook_search"
        and isinstance(result, list)
        and not result
    ):
        degraded_args = dict(arguments)
        degraded_args["top_k"] = arguments.get("top_k", 3) * 2
        print(f">>> 触发降级：top_k 翻倍，阈值降到 {DEGRADED_THRESHOLD}，重查一次")



        degraded = await _execute_with_retry(
            tool_name=tool_name,
            arguments=degraded_args,
            user_id=user_id,
            db=db,
            document_ids=document_ids,
            threshold_override=DEGRADED_THRESHOLD
        )

        if degraded:
            return {
                "success": True,
                "degraded": True,
                "note": (
                    "首次检索无结果，已放宽检索条件 "
                    "(top_k 翻倍、相似度阈值降至 0.15) "
                    "后得到以下结果。"
                ),
                "results": degraded,
            }

        return {
            "success": True,
            "degraded": True,
            "results": [],
            "note": (
                "已尝试放宽检索条件，教材中仍没有检索到"
                "相关内容。请明确告诉用户当前上传的教材中"
                "没有相关内容，不要编造教材来源。"
            ),
        }

    # ==========================================
    # 3. calculator 参数错误 → 不重试，直接报
    # ==========================================

    if (
        tool_name == "calculator"
        and isinstance(result, dict)
        and "error" in result
    ):
        return {
            "success": False,
            "error": "invalid_expression",
            "message": (
                f"计算表达式不合法：{result['error']}。"
                "请修正 expression 后重新调用 calculator。"
            ),
        }

    # ==========================================
    # 4. 正常成功，原样返回
    # ==========================================

    return result

async def execute_tool_call_batch(
        prepared_calls:List[Dict[str,Any]],#前一步处理好的调用
        user_id:int,
        document_ids:Optional[List[str]],
        seen_tool_calls:set[str],
        tool_runner:Optional[Callable[...,Any]]=None,
)->List[Dict[str,Any]]:

    batch_started_at = time.perf_counter()
    #限制本轮最多同时运行的工具数量
    semaphore=asyncio.Semaphore(MAX_PARALLEL_TOOL_CALLS)

    #按 tool_call_id 保存每个工具的结果
    result_by_id={}

    #收集本轮真正需要执行的调用
    calls_to_run=[]

    #只记录本批次已经安排执行的调用签名
    #用它拦截同一批里的重复调用，不代表调用已经成功
    batch_call_keys:set[str]=set()

    #记录每个tool_call_id对应的调用签名
    call_key_by_id:Dict[str,str]={}

    #先登记调用签名，拦截历史或本批次中的重复调用
    for prepared_call in prepared_calls:
        tool_call_id=prepared_call["tool_call_id"]
        tool_name=prepared_call["tool_name"]
        arguments=prepared_call["arguments"]
        validation_error = prepared_call.get("validation_error")

        if validation_error is not None:
            result_by_id[tool_call_id] = {
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "result": {
                    "success": False,
                    "error": "invalid_tool_arguments",
                    "message": validation_error,
                },
            }
            continue
        normalized_arguments=json.dumps(
            arguments,
            sort_keys=True,
            ensure_ascii=False,
        )

        call_key=f"{tool_name}:{normalized_arguments}"#和工具名组合成调用签名

        #如果这组工具名+参数以前已经出现过，就不执行他，并为他准备一个重复调用错误结果
        if call_key in seen_tool_calls or call_key in batch_call_keys:
            result_by_id[tool_call_id]={
                "tool_call_id":tool_call_id,
                "tool_name":tool_name,
                "result":{
                    "success":False,
                    "error":"duplicate_tool_call",
                    "message":"该工具和参数已经调用过",
                },
            }
            continue

        #先只登记为“本批次已安排”，还不算历史调用成功。
        batch_call_keys.add(call_key)
        call_key_by_id[tool_call_id]=call_key
        calls_to_run.append(prepared_call)

    #执行单条调用
    async def run_one(
            prepared_call:Dict[str,Any]
    )->Dict[str,Any]:
        tool_call_id=prepared_call["tool_call_id"]
        tool_name=prepared_call["tool_name"]
        arguments=prepared_call["arguments"]

        async def execute_with_resources():
            #先拿并发名额，名额用满时，这条调用会等前面的工具执行完
            async with semaphore:
                #为这次调用单独创建数据库回话。不能让几个并发工具共用同一个SQLAchemy Asession
                async with AsyncSessionLocal() as tool_db:
                    #分两种执行方式

                    #没有传入自定义执行器时，走普通Agent的工具执行与降级重试、降级逻辑
                    if tool_runner is None:
                        return await execute_tool_resilient(
                            tool_name=tool_name,
                            arguments=arguments,
                            user_id=user_id,
                            db=tool_db,
                            document_ids=document_ids
                        )
                    return await tool_runner(
                            tool_name=tool_name,
                            arguments=arguments,
                            user_id=user_id,
                            db=tool_db,
                            document_ids=document_ids,
                        )
        started_at=time.perf_counter()
        timeout_seconds = (
            TEXTBOOK_SEARCH_TIMEOUT_SECONDS
            if tool_name == "textbook_search"
            else TOOL_CALL_TIMEOUT_SECONDS
        )
        try:
            result=await asyncio.wait_for(
                execute_with_resources(),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Agent 工具调用超时 user_id=%s tool_call_id=%s "
                "tool_name=%s timeout_seconds=%s",
                user_id,
                tool_call_id,
                tool_name,
                timeout_seconds,
            )

            result = {
                "success": False,
                "error": "tool_timeout",
                "message": (
                    f"工具 {tool_name} 执行超过 "
                    f"{timeout_seconds} 秒，已超时。"
                ),
            }



        except PermissionError as error:
            result = {
                "success": False,
                "error": "permission_denied",
                "message": str(error),
            }
        except ValueError as error:
            result = {
                "success": False,
                "error": "invalid_argument",
                "message": str(error),
            }
        except Exception as error:
            logger.exception(
                "Agent 工具执行失败 user_id=%s tool_call_id=%s tool_name=%s",
                user_id,
                tool_call_id,
                tool_name,
            )

            result = {
                "success": False,
                "error": "tool_execution_failed",
                "message": "工具执行失败，请稍后重试。",
            }
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        error_code = (
            result.get("error")
            if isinstance(result, dict)
            else None
        )
        logger.info(
            "Agent 工具调用结束 user_id=%s tool_call_id=%s "
            "tool_name=%s elapsed_ms=%.1f error=%s",
            user_id,
            tool_call_id,
            tool_name,
            elapsed_ms,
            error_code or "-",
        )

        return {
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "result": result,
        }
    #gather 同时启动多个异步调用并等待他们完成。结果放进result_by_id
    execute_results=await asyncio.gather(
        *(run_one(prepared_call) for prepared_call in calls_to_run)
    )
    for execute_result in execute_results:
         tool_call_id=execute_result["tool_call_id"]
         tool_result=execute_result["result"]

         tool_failed=(
             isinstance(tool_result,dict)
             and tool_result.get("success") is False
         )
         if not tool_failed:
             call_key=call_key_by_id.get(tool_call_id)
             if call_key is not None:
                 seen_tool_calls.add(call_key)
         result_by_id[execute_result["tool_call_id"]]=execute_result

    batch_results = [
        result_by_id[prepared_call["tool_call_id"]]
        for prepared_call in prepared_calls
    ]

    failed_count = sum(
        isinstance(item["result"], dict)
        and item["result"].get("success") is False
        for item in batch_results
    )
    batch_elapsed_ms = (time.perf_counter() - batch_started_at) * 1000

    logger.info(
        "Agent 工具批次结束 user_id=%s total_calls=%s "
        "executed_calls=%s failed_calls=%s elapsed_ms=%.1f",
        user_id,
        len(prepared_calls),
        len(calls_to_run),
        failed_count,
        batch_elapsed_ms,
    )

    return batch_results
