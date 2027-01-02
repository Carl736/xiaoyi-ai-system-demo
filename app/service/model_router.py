from dataclasses import dataclass
from typing import Dict,Optional
from app.core.model_registry import DEFAULT_MODEL_ID

@dataclass(frozen=True)
class ModelRoute:
    """描述本次任务选择了哪个模型"""

    profile:str
    model_id:str
    reason:str

#根据Agent角色给出默认岗位：比如计算Agent默认选fast。教材研究Agent默认选balanced
ROLE_TO_PROFILE:Dict[str,str]={
    "calculator":"fast",
    "textbook_researcher":"balanced",
    "explainer":"balanced",
    "general":"balanced",
}

#根据传入的复杂度选档位，传入complex会优先选reasoning
COMPLEXITY_TO_PROFILE:Dict[str,str]={
    "simple":"fast",
    "normal":"balanced",
    "complex":"reasoning",
}

#把档位映射到注册表里的模型id
#现在只有一个模型，正常应该不同的档位选择不同的推理模型
PROFILE_TO_MODEL_ID:Dict[str,str]={
    "fast":DEFAULT_MODEL_ID,
    "balanced":DEFAULT_MODEL_ID,
    "reasoning":DEFAULT_MODEL_ID,
}

#如果有复杂度，那就覆盖agent角色的对应档位
def select_model_route(
        agent_role:str="general",
        complexity:Optional[str]=None,
)->ModelRoute:
    """根据Agent角色和任务复杂度，选择模型档位。"""

    normalized_role=agent_role.strip().lower()#去掉首位空格，转小写
    #查角色默认档位：.get意思是有就用有的没有就默认general
    role_profile=ROLE_TO_PROFILE.get(
        normalized_role,
        ROLE_TO_PROFILE["general"],
    )

    normalized_complexity = (
        complexity.strip().lower()
        if complexity is not None
        else ""
    )#复杂度名称

    #复杂度能查到用复杂度对应的档位，找不到回退刚才算出的角色默认档位
    profile=COMPLEXITY_TO_PROFILE.get(
        normalized_complexity,
        role_profile,
    )

    model_id=PROFILE_TO_MODEL_ID[profile]

    return ModelRoute(
        profile=profile,
        model_id=model_id,
        reason=(
            f"角色={normalized_role}，"
            f"任务复杂度={normalized_complexity}，"
            f"选择档位={profile}"
        ),
    )




































