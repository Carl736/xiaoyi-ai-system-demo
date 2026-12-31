from typing import Optional,List,Dict,Any

#定义每个Agent的职责、提示词和可用工具
AGENT_ROLES:Dict[str,Dict[str,Any]]={
    "textbook_researcher":{
        "description":"教材研究Agent",
        "prompt":(
            "你负责根据用户指定的教材查找知识依据。"
            "优先检索相关内容，必要时核对教材页码。"
            "回答时保留教材名称和页码，不编造引用。"
        ),
        "tools":[
            "textbook_search",
            "get_textbook_pages",
            "get_textbook_info",
            "list_user_textbooks",
        ],
    },
    "calculator":{
        "description":"数学计算Agent",
        "prompt":(
            "你负责处理数学计算任务。"
            "使用calculator获取准确计算结果。"
            "并根据需要说明计算步骤。"
        ),
        "tools":[
            "calculator",
        ],
    },
    "explainer": {
        "description": "知识讲解Agent",
        "prompt": (
            "你负责解释知识概念和整理已有结果。"
            "结合前置任务提供的教材依据和计算结果。"
            "用清楚、自然的语言回答。"
        ),
        "tools": [],
    },
    "general": {
        "description": "通用回答Agent",
        "prompt": (
            "你负责处理用户的一般问题。"
            "根据问题需要选择现有的工具。"
            "并给出清楚、准确的回答。"
        ),
        "tools": None,
    },
}

def normalize_agent_role(role:Optional[str])->str:
    """将角色名称规范为已有角色，未知角色使用通用Agent"""
    if not isinstance(role,str):
        return "general"

    role=role.strip()

    if role not in AGENT_ROLES:
        return "general"

    return role

def get_agent_role_config(role:Optional[str])->Dict[str,Any]:
    """取得对应角色配置"""
    normalized_role=normalize_agent_role(role)

    return AGENT_ROLES[normalized_role]
































