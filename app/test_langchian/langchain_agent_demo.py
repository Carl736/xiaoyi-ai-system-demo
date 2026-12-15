#本项目已有手写Agent循环：模型选择工具，代码执行工具，再把结果交回模型继续回答。
#该文件是把同类流程用langchain组件重新搭一遍，看看框架替我处理了什么，还能在哪里插入自己的逻辑
import asyncio

from app.service.calculator_tool import calculator as project_calculator
from langchain_core.tools import tool
import os
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI






@tool
def calculate(expression:str)->str:
    """计算数学表达式，适用于需要精确计算的问题

    Args:
        expression:数学表达式，例如12*3
    """
    result=project_calculator(expression)
    return str(result)

#假教材检索:因为此次独立实验没有登录用户和聊天请求，所以没有自然来源取值
#langchain会读取“”“中的注释信息，放进工具schema再提供给大模型
@tool
def textbook_search(
        question:str,
        top_k:int=3,
):
    """返回模拟教材检索结果

    Args:
        question:要搜索的教材问题。
        top_k：最多返回的教材数量
    """
    return (
        f"模拟教材检索结果，问题是: {question}"
        f"最多返回片段: {top_k}"
    )


tools=[calculate,textbook_search]


load_dotenv()

model=ChatOpenAI(
    model="deepseek-chat",
    api_key=os.environ["DEEPSEEK_API_KEY"],
    base_url="https://api.deepseek.com/v1",
)

agent= create_agent(
    model=model,
    tools=tools,
    system_prompt=(
            "你是一个学习助手"
            "精确计算时调用calculate"
            "询问教材内容时调用 textbook_search"
            "普通闲聊直接回答"
        ),
)
async def main():
    messages = []

    while True:
        question = input("你：").strip()

        if question == "退出":
            break

        messages.append({"role": "user", "content": question})

        result = await agent.ainvoke({"messages": messages})
        messages = result["messages"]

        print("小奕：", messages[-1].content)
        print(calculate.name, calculate.args, calculate.description)
        print(textbook_search.name, textbook_search.args, textbook_search.description)

if __name__=="__main__":
    asyncio.run(main())