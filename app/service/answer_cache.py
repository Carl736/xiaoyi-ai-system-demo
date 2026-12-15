import re
import unicodedata
import hashlib
import logging
logger = logging.getLogger(__name__)
from redis.exceptions import RedisError
from app.config import settings
from app.core.redis_client import redis_client
# 这些词只允许出现在问题开头，且后面要有标点或空格，
# 才会被当作礼貌开场白删除。
_GREETING_PREFIX_RE = re.compile(
    r"^(?:麻烦问一下|麻烦问下|老师好|您好|你好)(?=[\s，,、：:])"
)

# “请问”本身是完整的礼貌开场白，可以直接从开头删除。
_PLEASE_ASK_PREFIX = "请问"

# 删除常见自然语言标点。
# 英文小数点、千分位逗号和时间中的冒号会保留，例如 3.14、1,000、12:30。
_NATURAL_PUNCTUATION_RE = re.compile(
    r"[，。？！；：、…“”‘’\"?！]+|(?<!\d)[,.:](?!\d)"
)

# 删除中文字符之间的空格，但保留英文单词之间的空格。
_CHINESE_SPACE_RE = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")

# 去掉数学运算符两边的空格，例如 “1 + 2” 变成 “1+2”。
_OPERATOR_SPACE_RE = re.compile(r"\s*([+\-*/=])\s*")

#把不同写法整理成同一问题
def normalize_question(question: str) -> str:
    """按固定规则整理问题文本，用于生成问答缓存 key。"""
    if not isinstance(question, str):
        raise TypeError("question 必须是字符串")

    # 统一全角/半角形式，去首尾空格，并统一英文大小写。
    text = unicodedata.normalize("NFKC", question).casefold().strip()

    # 删除开头的“请问”。
    if text.startswith(_PLEASE_ASK_PREFIX):
        #检查文字是不是以某个词开头
        text = text[len(_PLEASE_ASK_PREFIX):].lstrip()

    # 删除带明确边界的礼貌开场白。
    # 例如“你好，……”会删除；“你好像……”不会误删“你好”。
    while True:
        match = _GREETING_PREFIX_RE.match(text)
        if match is None:
            break
        text = text[match.end():].lstrip()

    # 去掉自然语言标点。
    text = _NATURAL_PUNCTUATION_RE.sub("", text)

    # 整理空白和运算符空格。
    text = _CHINESE_SPACE_RE.sub("", text)
    text = _OPERATOR_SPACE_RE.sub(r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()

    return text


# 这些表达通常依赖前文，或可能包含需要新建的用户记忆；保守地不缓存。
_CACHE_BYPASS_MARKERS = (
    "它", "这个", "那个", "这件事", "这一步", "这道题",
    "刚才", "刚刚", "前面", "上一题", "上一个", "接着", "继续",
    "我", "记住", "以后",
)


def is_question_cacheable(question: str) -> bool:
    """只允许看起来独立、且不带明显新记忆表达的问题使用答案缓存。"""
    normalized_question = normalize_question(question)
    if not normalized_question:
        return False

    return not any(
        marker in normalized_question
        for marker in _CACHE_BYPASS_MARKERS
    )


def build_answer_cache_key(
        question:str,
        user_id:int,
        document_ids:list[str] |None=None
)->str:
    normalized_question=normalize_question(question)

    if not normalized_question:
        raise ValueError("问题归一化后为空，不能生成缓存key")

    #没指定教材表示搜索该用户的全部教材；
    #指定教材时先排序，避免同一组id因传入顺序不同生成不同key
    if document_ids is None:
        document_scope="all"
    else:
        document_scope= "selected:" + ",".join(sorted(set(document_ids)))

    #SHA-256把文字变成固定长度的标识
    #他不是加密，只是让key不必直接包含完整问题和教材id
    question_hash=hashlib.sha256(
        normalized_question.encode("utf-8")
    ).hexdigest()

    document_hash = hashlib.sha256(
        document_scope.encode("utf-8")
    ).hexdigest()

    return (
        f"answer:v1:"
        f"user:{user_id}:"
        f"docs:{document_hash}:"
        f"question:{question_hash}"
    )

#让Redis读写答案，并设置过期时间
async def get_cached_answer(key:str)->str |None:
    try:
        answer=await redis_client.get(key)
    except RedisError as exc:
        logger.warning(
            "问答缓存读取失败，继续走Agent，异常类型%s",
            type(exc).__name__
        )
        return None

    if answer is None:
        logger.debug("问答缓存未命中")
        return None
    logger.debug("问答缓存命中")
    return answer

async def set_cached_answer(key:str,answer:str)->None:
    try:
        await redis_client.set(
            key,
            answer,
            ex=settings.settings.answer_cache_ttl_seconds,
        )
    except RedisError as exc:
        logger.warning(
            "问答缓存写入失败，答案仍正常回答，异常类型%s",
            type(exc).__name__,
        )


#教材或长期记忆变化时，清掉该用户的旧答案
#分批次找key，没100个删除一次，最后不足100个也会被删除
#不用KEYS一次性扫全库，因为数据量大的时候会阻塞REDIS
async def invalidate_user_answer_cache(user_id:int)->None:
    pattern = f"answer:v1:user:{user_id}:*"
    deleted_count = 0
    batch = []

    try:
        async for cache_key in redis_client.scan_iter(
            match=pattern,
            count=100,
        ):
            batch.append(cache_key)

            #每次最多删100个，避免一次累计太多key：
            if len(batch) >=100:
                deleted_count+=await redis_client.delete(*batch)
                batch.clear()
        if batch:
            deleted_count+=await redis_client.delete(*batch)
    except RedisError as exc:
        logger.warning(
            "清理用户问答缓存失败，旧缓存最迟由TTL清理，user_id=%s,异常类型%s",
            user_id,
            type(exc).__name__,
        )
        return

    if deleted_count:

        logger.info(
            "已清理用户问答缓存，user_id=%s,删除数量=%d",
            user_id,
            deleted_count,
        )














