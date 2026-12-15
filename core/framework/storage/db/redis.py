"""Redis 连接：创建客户端、启动/关闭连接与依赖注入 getter，配置来自 config.settings。"""
from typing import Optional

import redis
from fastapi import FastAPI, Request
from redis import AuthenticationError, RedisError
from redis.asyncio import Redis

from config.settings import settings
from core.framework.cache_tools import cache
from core.framework.exception import BizException
from core.framework.log_tools import logger


def create_redis_client() -> Redis:
    """按当前配置创建 redis 异步客户端。"""
    return redis.asyncio.Redis(**settings.redis_config)


def redis_getter(request: Request) -> Redis:
    """
    获取 redis 数据库对象

    全局挂载，使用一个数据库对象
    """
    if not settings.REDIS_DB_ENABLE:
        raise BizException("请先配置Redis数据库链接并启用！", desc="请启用 config/.env*: REDIS_DB_ENABLE")
    return request.app.state.redis


# 连接redis
async def connect_redis(app: FastAPI, status: bool):
    """
    连接redis
    :param app:
    :param status:
    :return:
    """
    if status:
        logger.info("连接Redis")
        rd = create_redis_client()
        app.state.redis = rd
        try:
            response = await rd.ping()
            if response:
                logger.info("Redis 连接成功")
                cache.init_redis(app.state.redis)
            else:
                logger.error("Redis 连接失败：PING 无响应，检查 Redis 地址与配置")
        except AuthenticationError as e:
            raise AuthenticationError(f"Redis 连接认证失败，用户名或密码错误: {e}")
        except TimeoutError as e:
            raise TimeoutError(f"Redis 连接超时，地址或者端口错误: {e}")
        except RedisError as e:
            raise RedisError(f"Redis 连接失败: {e}")
    else:
        logger.info("Redis 连接关闭")
        try:
            if app.state.redis:
                await app.state.redis.connection_pool.disconnect()
                connected: Optional[Redis] = cache.get_redis_connect()
                if connected is not None:
                    await connected.close()
        except Exception as e:
            logger.warning("关闭 Redis 连接时出现异常")
            logger.error(f"关闭Redis连接异常: {e}")


__all__ = [
    "create_redis_client",
    "redis_getter",
    "connect_redis",
]
