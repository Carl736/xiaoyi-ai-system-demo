#Client：代你给Server传话的程序
#内包含：
#stdio：Client和Server之间用同一台电脑上的输入输出通道传消息，不经过网页所以无http
#Session：一次MCP对话连接：先握手，再列工具，调用工具。
#list_tools；问Server“你提供哪些工具？”
#call_tool:告诉Server“调用这个工具，参数是这些”
#result.content:Server回来的内容。你的Server把检索结果装成JSON文本，所以Client收到后可以解析他
import json
import asyncio
import sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

async def main():
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp.textbook_server"],
        cwd=PROJECT_ROOT,
    )#告诉MCP SDK：请启动一个独立的Py子进程来运行Server

    async with stdio_client(server_params) as (read_stream,write_stream):
        #建立两条通信流：Client想Server消息，Client像Server收消息

        #创建一个MCP Session
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()#初始化会话：握手，确认MCP可以开始
            print("已连接到教材检索Server")

            tools_result=await session.list_tools()#Client发送tools/list请求

            for tool in tools_result.tools:
                print("工具名：", tool.name)
                print("工具说明：", tool.description)

            #请求Server执行教材检索

            result = await session.call_tool(
                "textbook_search",
                {
                    "question": "牛顿莱布尼茨公式是什么？",
                    "user_id": 7,
                    "document_ids": ["8a5cb39d-bae1-4c7d-93dc-f53bfd4699e2"],
                    "top_k": 3,
                },
            )
            if result.isError:
                print("工具执行返回错误：")

            for item in result.content:
                if item.type != "text":
                    continue

                if result.isError:
                    print("工具调用失败：", item.text)
                    continue

                chunks = json.loads(item.text)
                print(json.dumps(chunks, ensure_ascii=False, indent=2))
if __name__ == "__main__":
    asyncio.run(main())