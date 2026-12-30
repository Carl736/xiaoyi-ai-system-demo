#接入deepseek大模型

from pathlib import Path

from pydantic_settings import BaseSettings

PROJECT_ROOT = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    database_url: str = ""
    deepseek_api_key: str = ""  # 钥匙只从 .env 读，代码里不留
    use_langgraph_agent:bool =False
    redis_host:str ="127.0.0.1"
    redis_port:int =6379

    answer_cache_ttl_seconds:int=600

    pdf_ocr_enabled: bool = True
    pdf_ocr_min_native_chars: int = 40
    pdf_ocr_render_scale: float = 2.5

    # Optional page-level chart, diagram, and formula understanding.
    # It uses a separately configured OpenAI-compatible vision model.
    pdf_visual_enabled: bool = False
    pdf_visual_api_key: str = ""
    pdf_visual_base_url: str = ""
    pdf_visual_model: str = ""
    pdf_visual_max_pages: int = 100
    pdf_visual_render_scale: float = 1.8
    pdf_visual_timeout_seconds: float = 60.0

    faiss_index_base:str="data/vectors/faiss_ivf_20261205_164748"

    #IVF索引参数：先作为候选版本的初始值，之后用语料评测调整
    faiss_ivf_nlist:int=100#构建IVF时，把向量划成100个列表
    faiss_ivf_nprobe:int=32#查询时检查距离问题向量最近的32个列表
    faiss_ivf_min_vectors:int=10_000#少于这个规模不触发IVF构建，避免小索引为了用IVF反而增加复杂度
    class Config:
        env_file = PROJECT_ROOT / ".env"  # 固定从项目根目录读取，不依赖启动工作目录

settings = Settings()
