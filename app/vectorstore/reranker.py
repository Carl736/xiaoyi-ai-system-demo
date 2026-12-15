#输入：question、rrf得到的候选chunk列表、最终topk
#输出：重排后的chunk列表，数量不超过topk
import asyncio
import logging
import threading#导入线程锁，服务可能同时收到多个请求，锁用来保护模型加载和模型推理，避免多个请求同时创建模型占用额外内存
from typing import Any

logger=logging.getLogger(__name__)

MODEL_NAME="BAAI/bge-reranker-v2-m3"
_model:Any =None
_model_lock=threading.Lock()#创建一把线程锁，多个线程同时进入需要保护的代码时只允许一个通过

def _get_model():
    """第一次调用时加载模型，之后复用同一个模型实例"""
    global _model#告诉Py 函数内部要读写的是文件级的_model，不是新建一个同名局部变量

    with _model_lock:
        #检查模型是否尚未加载，第一次调用时成立
        if _model is None:
            #放在函数里导入，避免应用一启动时就加载整套模型库
            from sentence_transformers import CrossEncoder

            _model =CrossEncoder(
                MODEL_NAME,#bge重排模型
                device="cpu",#cpu上运行，不依赖显卡
                max_length=512,#限制模型输入的最大token长度，超过的部分会被截断
            )
    return _model

#同步完成候选打分和排序
def _rerank_sync(
        question:str,
        candidates:list[dict],#RRF返回的候选chunk列表
        top_k:int
)->list[dict]:
    """同步执行模型打分；外层会把它放在工作线程，不会占用异步主流程"""

    #从候选中筛，满足三个条件：必须是字典、text是字符串、不为空
    usable_candidates = [
        item
        for item in candidates
        if isinstance(item, dict)
           and isinstance(item.get("text"), str)
           and item["text"].strip()
    ]

    if not usable_candidates:
        return []

    try:
        model=_get_model()

        #对每一对 “问题，候选文本”分别判断相关性
        pairs=[
            [question,item["text"]]
            for item in usable_candidates
        ]

        #推理使用锁，同一时间只让一个请求执行模型推理
        #避免多个请求一起跑模型时增加内存压力
        with _model_lock:
            scores=model.predict(
                pairs,
                batch_size=2,#每批最多处理两对，降低内存阈值
                show_progress_bar=False#不在服务日志里输出进度条
            )
            ranked=[]

            #候选和分数匹配
            for item,score in zip(usable_candidates,scores):
                result =dict(item)#复制原始字典，避免直接修改原始RRF候选数据
                result["rerank_score"]=float(score)#模型分数存入新字段
                ranked.append(result)
            ranked.sort(
                key=lambda item:item["rerank_score"],
                reverse=True
            )

            return ranked[:top_k]
    except Exception as exc:

        logger.warning(
            "Reranker 执行失败，回退RRF排名，异常类型%s",
            type(exc).__name__,
        )
        return [dict(item) for item in candidates[:top_k]]

#提供给异步服务使用的入口
async def rerank_candidates(
        question:str,
        candidates:list[dict],
        top_k:int,
)->list[dict]:
    """异步接口:把耗时的模型加载和推理放在工作线程"""
    if not isinstance(top_k,int) or isinstance(top_k,bool) or top_k<0:
        raise ValueError("top_k 必须是非负整数")

    if top_k==0 or not question.strip():
        return []

    return await asyncio.to_thread(
        _rerank_sync,
        question,
        candidates,
        top_k
    )























































