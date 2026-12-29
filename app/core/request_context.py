from contextvars import ContextVar

#ContextVar会为每个异步请求保存自己的ID，避免并发请求串号；不在HTTP请求里的日志默认显示-
request_id_context:ContextVar[str] = ContextVar(
    "request_id",
    default="-"
)