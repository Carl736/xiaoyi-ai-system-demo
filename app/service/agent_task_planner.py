#任务规划器：让Agent在执行工具前先把用户的复合请求拆成有编号
#有依赖关系的子任务
#plan_agent_task:获取可用工具名称-》请求deepseek生成任务计划-》validate_task_paln->返回合法任务列表
import re
import json
from typing import Any,Dict,List,Optional,Set
from app.core.llm_client import get_llm_client
from app.core.model_registry import get_model_config
from app.service.model_router import select_model_route
from app.service.agent_tool import TOOLS,is_page_only_lookup
from app.service.agent_roles import (
    AGENT_ROLES,
    normalize_agent_role,
)
MAX_PLANNED_TASK=10#一次最多接受十个规划任务，防止模型把计划拆的过大

#从TOOLS中提取所有工具名，返回一个集合
def get_available_tool_names()->Set[str]:
    """从现有工具定义中取得工具名称，供规划结果校验。"""
    return {
        tool["function"]["name"]
        for tool in TOOLS
    }

def validate_task_plan(
    payload: Dict[str, Any],
)->List[Dict[str,Any]]:
    """检查模型生成的子任务计划是否合法。"""
    tasks = payload.get("tasks")

    if not isinstance(tasks, list) or not tasks:
        raise ValueError("任务计划必须包含至少一个子任务")

    if len(tasks) > MAX_PLANNED_TASK:
        raise ValueError(
            f"一次最多规划 {MAX_PLANNED_TASK} 个子任务，"
            f"当前收到 {len(tasks)} 个"
        )

    available_tool_names = get_available_tool_names()
    task_by_id: Dict[str, Dict[str, Any]] = {}

    # 第一遍：登记全部任务，允许依赖排在后面的任务。
    for task in tasks:
        if not isinstance(task, dict):
            raise ValueError("每个子任务都必须是对象")

        task_id = task.get("task_id")
        question = task.get("question")
        depends_on = task.get("depends_on", [])
        tool_hints = task.get("tool_hints", [])
        agent_role = normalize_agent_role(task.get("agent_role"))

        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("子任务缺少有效的 task_id")

        task_id = task_id.strip()

        if task_id in task_by_id:
            raise ValueError(f"子任务 ID 重复：{task_id}")

        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"子任务 {task_id} 缺少有效的 question")

        if not isinstance(depends_on, list):
            raise ValueError(f"子任务 {task_id} 的 depends_on 必须是列表")

        if not all(isinstance(item, str) for item in depends_on):
            raise ValueError(f"子任务 {task_id} 的依赖 ID 必须是字符串")

        if not isinstance(tool_hints, list):
            raise ValueError(f"子任务 {task_id} 的 tool_hints 必须是列表")

        if not all(isinstance(name, str) for name in tool_hints):
            raise ValueError(f"子任务 {task_id} 的工具名称必须是字符串")

        unknown_tools = [
            tool_name
            for tool_name in tool_hints
            if tool_name not in available_tool_names
        ]

        if unknown_tools:
            raise ValueError(
                f"子任务 {task_id} 包含项目中不存在的工具：{unknown_tools}"
            )
        #以 t1，t2等task_id为键的完整任务字典
        task_by_id[task_id] = {
            "task_id": task_id,
            "question": question.strip(),
            "agent_role":agent_role,
            "depends_on": depends_on,
            "tool_hints": tool_hints,
            "status": "pending",
            "result": None,
        }

    # 第二遍：任务全集已建立，再检查依赖是否存在和是否依赖自己。
    for task_id, task in task_by_id.items():
        for dependency_id in task["depends_on"]:
            if dependency_id not in task_by_id:
                raise ValueError(
                    f"子任务 {task_id} 依赖了不存在的任务：{dependency_id}"
                )

            if dependency_id == task_id:
                raise ValueError(f"子任务 {task_id} 不能依赖自己")

    # 第三遍：递归检查依赖关系有没有形成环。
    visiting: Set[str] = set()#当前正在检查的任务
    visited: Set[str] = set()#已经检查完毕的任务

    def visit(current_task_id: str) -> None:
        if current_task_id in visiting:
            raise ValueError("任务依赖关系形成循环，无法执行")

        if current_task_id in visited:
            return

        visiting.add(current_task_id)

        for dependency_id in task_by_id[current_task_id]["depends_on"]:
            visit(dependency_id)

        visiting.remove(current_task_id)
        visited.add(current_task_id)

    for task_id in task_by_id:
        visit(task_id)

    return list(task_by_id.values())#把字典中的任务对象取出来，再转换成列表

#请求模型生成计划
#接收用户问题和可选教材范围，返回任务字典列表
async def plan_agent_tasks(
        question:str,
        document_ids:Optional[List[str]]=None,
)->List[Dict[str,Any]]:
    """将用户的复合请求拆成子任务，并校验计划"""
    has_selected_textbooks=bool(document_ids)#是否选择了教材
    available_tool_names=sorted(get_available_tool_names())#把工具名排序，方便稳定传给模型
    normalized_question = re.sub(r"\s+", "", question.lower())#问题转小写并删除空白
    explicit_pages = re.findall(r"第(\d+)页", normalized_question)#找出“第数字页”里的数字

    normalized_question = re.sub(r"\s+", "", question.lower())
    explicit_pages = re.findall(r"第(\d+)页", normalized_question)


    is_multi_page_lookup = (
            len(set(explicit_pages)) > 1
            and is_page_only_lookup(question)
    )
    #如果问题仅仅只要求查询页码
    if is_multi_page_lookup:
        return validate_task_plan({
            "tasks": [
                {
                    "task_id": "t1",
                    "question": question,
                    "agent_role":"textbook_researcher",
                    "depends_on": [],
                    "tool_hints": ["get_textbook_pages"],
                }
            ]
        })
    #在模型请求前取得路由结果
    model_route = select_model_route(
        agent_role="general",
        complexity="normal",
    )

    model_config = get_model_config(model_route.model_id)
    model_client = get_llm_client(model_route.model_id)

    #对于普通复合问题的处理
    response = await model_client.chat.completions.create(
            model=model_config.model_name,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是任务规划器，只负责拆分任务，不负责回答问题。"
                        "只在用户明确提出多个子问题时拆分任务。"
                        "同一知识点即使同时要求解释、举例或引用页码，也属于一个任务。"
                        "不要把教材检索、页码核对和组织答案拆成多个相互依赖的任务。"
                        "把用户明确提出的子问题拆成可独立处理的任务。"
                        "彼此独立的任务不要设置依赖；必须使用前一个任务结果的，"
                        "才填写 depends_on。不要拆成没有实际价值的碎片。"
                        "task_id 使用 t1、t2 这样的唯一字符串。"
                        "为每个任务选择一个 agent_role。"
                        "教材检索、核对原文和页码使用 textbook_researcher。"
                        "精确数学计算使用 calculator。"
                        "结合已有任务结果进行知识讲解使用 explainer。"
                        "普通问候、闲聊及无法明确分类的问题使用 general。"
                        "agent_role 必须从这四个角色中选择。"
                        "tool_hints 只能填写可用工具名称，也可以是空列表。"
                        "最多规划 10 个任务。只返回 JSON，不要带 Markdown。"
                        "每次必须返回至少一个任务。"
                        "单个问题、问候或闲聊也应将原问题作为一个任务。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "question": question,
                        "has_selected_textbooks": has_selected_textbooks,
                        "available_tools": available_tool_names,
                        "available_agent_roles":list(AGENT_ROLES),
                        "required_format": {
                            "tasks": [
                                {
                                    "task_id": "t1",
                                    "question": "这个子任务要解决的问题",
                                    "agent_role":"general",
                                    "depends_on": [],
                                    "tool_hints": [],
                                }
                            ]
                        },
                    },
                    ensure_ascii=False,
                ),
            },
        ],
    )
    content = response.choices[0].message.content

    if not content:
        raise ValueError("模型没有返回任务计划")

    try:
        payload=json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError("模型返回的任务计划不是合法 JSON") from error

    if not isinstance(payload, dict):
        raise ValueError("任务计划顶层必须是 JSON 对象")

    return validate_task_plan(payload)

