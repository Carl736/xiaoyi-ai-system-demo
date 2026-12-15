import uuid
from datetime import datetime, timedelta
from starlette import status
from fastapi import HTTPException, Header, Depends
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials

from sqlalchemy import select, update

from app.db.database import get_db
from app.utils import pwd_security
from sqlalchemy.ext.asyncio import AsyncSession
from app.model.user import User, UserToken
from app.schemas.user_schema import UserRequest, UserInfoResponse, UserAuthResponse, UserUpdateRequest,UserChangePwdRequest
from app.core.redis_client import redis_client
import logging
from redis.exceptions import RedisError


logger = logging.getLogger(__name__)
async def get_user_by_username(db:AsyncSession,username:str):
    stmt=select(User).where(User.username==username)
    result=await db.execute(stmt)
    return result.scalar_one_or_none()
async def create_user(db:AsyncSession,user_data:UserRequest):
    #先对密码加密，再去新增用户
    hash_pwd=pwd_security.get_hash_password(user_data.password)
    user=User(
        username=user_data.username,
        password=hash_pwd
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user
async def create_token(db:AsyncSession,user_id:int):
    token=str(uuid.uuid4())
    exprire_at=datetime.now()+timedelta(days=7,hours=2)
    stmt=select(UserToken).where(UserToken.user_id==user_id)
    result=await db.execute(stmt)
    user_token=result.scalar_one_or_none()
    #如果有则更新
    old_token=user_token.token if user_token else None
    if user_token:
        user_token.token=token
        user_token.expires_at=exprire_at
        #如果没有则创建·
    else:
        user_token=UserToken(
            user_id=user_id,
            token=token,
            expires_at=exprire_at
        )
        db.add(user_token)
    await db.commit()

    if old_token:
        cache_key = f"token:{old_token}"
        try:
            await redis_client.delete(cache_key)
        except RedisError as exc:
            logger.warning(
                "Redis 旧缓存删除失败，异常类型%s.",
                type(exc).__name__,
            )
    return token

async def authenticate_user(db:AsyncSession,username:str,password:str):
    user=await get_user_by_username(db,username)
    if not user:
        return None
    if not pwd_security.verify_password(password,user.password):
        return None
    return user

async def get_user_by_token(db:AsyncSession,token:str):
    stmt=select(UserToken).where(UserToken.token==token)
    result=await db.execute(stmt)
    do_token=result.scalar_one_or_none()

    if not do_token or do_token.expires_at<datetime.now():
        return None

    user_id=do_token.user_id
    expires_at=do_token.expires_at

    return user_id,expires_at



security=HTTPBearer()
async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),#从请求头中取出token放入参数
    db: AsyncSession = Depends(get_db)
):
    token = credentials.credentials

    if not token:
        raise HTTPException(
            status_code=401,
            detail="Token 为空"
        )
    cache_key = f"token:{token}"

    #先查Redis。Redis 故障时记录警告，再继续查PostgreSQL。
    try:
        redis_available = True#在这次请求里Redis是否还能使用
        cached_user_id=await redis_client.get(cache_key)

    except RedisError as exc:
        redis_available = False
        logger.warning(
            "Redis GET 失败，回退PostgreSQL，异常类型：%s",
            type(exc).__name__,
        )
        cached_user_id = None
    else:
        if cached_user_id is None:
            logger.debug("Token 缓存未命中")

    if cached_user_id is not None:
        try:
            user_id=int(cached_user_id)
        except ValueError:
            #缓存时损坏时按未命中处理，重新向PostgreSQL 验证。
            logger.warning("Token 缓存值不是有效的user_id，回退PostgreSQL")
        else:
            logger.debug("Token 缓存命中")
            return user_id
    token_data = await get_user_by_token(
        db=db,
        token=token
    )
    if token_data is None:
        raise HTTPException(
            status_code=401,
            detail="无效令牌，可能已过期"
        )

    user_id, expires_at=token_data
    remaining_seconds=int((expires_at-datetime.now()).total_seconds())
    ttl=min(3600,remaining_seconds)

    if ttl > 0 and redis_available:
        #这样get已确认redis不可用时，本次请求只查pgl，不再额外等待一次set超时
        try:
            await redis_client.set(
                cache_key,
                str(user_id),
                ex=ttl,
            )
        except RedisError as exc:
            logger.warning(
                "Redis SET 失败，继续使用PostgreSQL 验证结果，异常类型%s",
                type(exc).__name__,
            )
    return user_id

async def update_user(
    db: AsyncSession,
    user_data: UserUpdateRequest,
    user_id: int,
):
    values = user_data.model_dump(
        exclude_unset=True,
        exclude_none=True,
    )

    stmt = (
        update(User)
        .where(User.id == user_id)
        .values(**values)
    )
    await db.execute(stmt)
    await db.commit()

    return await get_user_by_id(db, user_id)


async def change_password(
    db: AsyncSession,
    password_data: UserChangePwdRequest,
    user_id: int,
):
    user = await get_user_by_id(db, user_id)
    if not user:
        return False

    if not pwd_security.verify_password(
        password_data.old_password,
        user.password,
    ):
        return False

    new_hash_pwd = pwd_security.get_hash_password(
        password_data.new_password
    )
    stmt = (
        update(User)
        .where(User.id == user_id)
        .values(password=new_hash_pwd)
    )
    await db.execute(stmt)
    await db.commit()
    return True

async def get_user_by_id(db: AsyncSession, user_id: int):
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()