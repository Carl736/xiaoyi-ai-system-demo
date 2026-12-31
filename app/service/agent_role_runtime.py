from typing import Any,Dict,List,Optional

from app.service.agent_roles import (
    get_agent_role_config,
    normalize_agent_role,
)
from app.service.agent_tool import TOOLS,get_required_tool_names

def resolve_agent_role(
    agent_role: str,
    question: str,
    document_ids: Optional[List[str]],
    has_dependency_results: bool = False,
) -> str:
    """确定本次任务实际使用的角色。"""

    role = normalize_agent_role(agent_role)
    config = get_agent_role_config(role)
    allowed_tools = config["tools"]

    if allowed_tools is None:
        return role

    reuse_dependency_results = (
        role == "explainer"
        and has_dependency_results
    )

    required_tools = set(
        get_required_tool_names(
            question=question,
            document_ids=document_ids,
            reuse_dependency_results=reuse_dependency_results,
        )
    )

    if not required_tools.issubset(set(allowed_tools)):
        return "general"

    return role

def get_role_tools(agent_role:str)->List[Dict[str,Any]]:
    """取得当前角色对应的工具定义"""
    #例如传入calculator 返回的列表就只有计算器的工具定义，general返回全部工具，explainer返回空列表
    config=get_agent_role_config(agent_role)
    allowed_tools=config["tools"]

    if allowed_tools is None:
        return list(TOOLS)

    return [
        tool
        for tool in TOOLS
        if tool["function"]["name"] in allowed_tools
    ]

def mark_unavailable_tool_calls(
    prepared_calls: List[Dict[str, Any]],
    agent_role: str,
) -> None:
    """标记不属于当前角色的工具调用"""
    available_name={
        tool["function"]["name"]
        for tool in get_role_tools(agent_role)
    }

    for call in prepared_calls:
        if(
            call["validation_error"] is None
            and call["tool_name"] not in available_name
        ):
            call["validation_error"]=(
                f"当前角色{agent_role}无法使用工具"
                f"{call['tool_name']}"
            )
































