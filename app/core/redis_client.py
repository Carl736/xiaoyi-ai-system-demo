from redis.asyncio import Redis
from app.config import settings
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
redis_client=Redis(
    host=settings.settings.redis_host,
    port=settings.settings.redis_port,
    decode_responses=True,  # 让 Redis 返回 Python 字符串
    socket_connect_timeout=2,#最多等2s 建立redis连接。如果VM关机或网络不通就报错
    socket_timeout=2,#连接上后等Redis响应最多2s。卡住不响应也能及时报错
    retry=Retry(NoBackoff(), 0),#Redis 8 默认会对连接错误重试 3 次，单次超时设为 2 秒时，总等待仍可能很长
)
