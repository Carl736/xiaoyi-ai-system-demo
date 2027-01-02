#新加的 agent_task_synthesizer.py 会把原问题和每项任务的答案、状态再交给模型，
#请它整理成一段连贯回答：去掉重复内容，保留已有的教材来源和页码，
#并说明哪些任务没完成。
import json
from typing import Any, Dict, List

from app.core.llm_client import get_llm_client
from app.core.model_registry import get_model_config
from app.service.model_router import select_model_route
from app.core.answer_style import CLAUDE_STYLE_PROMPT


async def synthesize_task_results(
    original_question: str,
    task_results: List[Dict[str, Any]],
) -> str:
    """根据各子任务结果，整理出对原问题的完整答复。"""
    results_for_model = []

    for task in task_results:
        task_result = task.get("result") or {}

        results_for_model.append({
            "task_id": task["task_id"],
            "question": task["question"],
            "status": task["status"],
            "answer": task_result.get("answer", ""),
        })

    model_route = select_model_route(
        agent_role="explainer",
        complexity="normal",
    )

    model_config = get_model_config(model_route.model_id)
    model_client = get_llm_client(model_route.model_id)

    response = await model_client.chat.completions.create(
        model=model_config.model_name,
        temperature=0.2,
        messages=[
            {
                "role": "system",
                "content": (
                    "你负责整合多个子任务的结果，回答用户原始问题。"
                    "只能根据提供的子任务结果组织答案，不要补造事实、教材内容或页码。"
                    "保留已有的教材来源和页码。"
                    "如果某项任务状态不是 succeeded，明确说明该部分未完成；"
                    "不要把失败任务说成成功。"
                    "删除重复内容，让答案连贯、清楚。"
                ) + "\n\n" + CLAUDE_STYLE_PROMPT,
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "original_question": original_question,
                        "task_results": results_for_model,
                    },
                    ensure_ascii=False,
                ),
            },
        ],
    )

    answer = response.choices[0].message.content

    if not answer:
        raise RuntimeError("任务结果汇总模型没有返回答案")

    return answer
