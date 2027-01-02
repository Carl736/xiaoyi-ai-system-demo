#模型注册表
from dataclasses import dataclass,field
from typing import Dict
from app.config import settings

@dataclass(frozen=True)
class ModelConfig:
    """一个模型的统一配置"""
    provider:str
    model_name:str
    base_url:str
    api_key:str=field(repr=False)
    timeout_seconds:float=90.0
    max_retries:int=1

DEFAULT_MODEL_ID="deepseek_default"

MODEL_REGISTRY:Dict[str,ModelConfig]={
    "deepseek_default":ModelConfig(
        provider="deepseek",
        model_name="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        api_key=settings.settings.deepseek_api_key,
        timeout_seconds=90.0,
        max_retries=1,
    ),
}

def get_model_config(model_id:str)->ModelConfig:
    """根据模型id取配置，不存在时给出清楚的错误"""

    model_config=MODEL_REGISTRY.get(model_id)

    if model_config is None:
        raise ValueError(f"模型注册表中没有配置 model_id={model_id}")

    return model_config
















