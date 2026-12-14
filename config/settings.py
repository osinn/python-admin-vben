"""全局配置：按环境加载不同的 .env 文件。
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import redis
from fastapi import FastAPI
from fastapi.security import OAuth2PasswordBearer
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from redis import AuthenticationError, RedisError

# 导入公共环境配置
from core.framework.cache_tools import cache
from core.framework.log_tools import logger, setup_logging
from core.framework.scheduler_tools import job_scheduler, scheduler_manager
from core.framework.tools import import_modules_async
from core.utils.ip_utils_ip2region import ip_location_service

# 项目根目录：基于文件位置计算，不依赖进程的工作目录
BASE_DIR = Path(__file__).resolve().parent.parent
# 配置文件目录
CONFIG_DIR = BASE_DIR / "config"

# 环境标识：只认真实环境变量（兼容旧的 ENVIRONMENT 写法），未设置时按开发环境处理
APP_ENV: str = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "dev").strip().lower()

# 出厂默认密钥：仅用于本地开发，生产环境启动时会被 _guard_prod 拦下
DEFAULT_SECRET_KEY = "09d25e094faa6ca2556c818166b7a9563b93f7099f6f0f4caa6cf63b88e8d3e7"


def resolve_env_files() -> tuple[str, ...]:
    """计算要加载的 .env 文件列表，靠后的文件优先级更高。

    ``ENV_FILE`` 存在时（Docker 镜像里固定为 ``docker``）只加载 ``config/.env.docker``，
    以免镜像内的连接地址被外部基线文件覆盖；否则按「基线 + 环境覆盖」分层加载。

    Returns:
        待加载的文件路径元组；文件不存在时 pydantic-settings 会自动跳过，不报错。
    """
    env_file = os.getenv("ENV_FILE")
    if env_file:
        # 兼容两种命名：config/.env.{ENV_FILE} 与 config/{ENV_FILE}
        candidates = (CONFIG_DIR / f".env.{env_file}", CONFIG_DIR / env_file)
        for candidate in candidates:
            if candidate.exists():
                return (str(candidate),)
        return (str(candidates[0]),)
    return (str(CONFIG_DIR / ".env"), str(CONFIG_DIR / f".env.{APP_ENV}"))


class Settings(BaseSettings):
    """全局配置，按环境分层加载，字段声明即最终兜底默认值。

    通过 ``env_file`` 元组实现分层：靠后的文件优先级更高，
    因此 ``.env.{APP_ENV}`` 会覆盖 ``.env`` 中的同名字段。
    两个文件都不存在时也不会报错，直接使用类默认值。
    """

    model_config = SettingsConfigDict(
        env_file=resolve_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 运行环境：dev 开发 / test 测试 / prod 生产
    APP_ENV: Literal["dev", "test", "prod"] = APP_ENV  # type: ignore[assignment]
    # 调试模式：仅开发环境默认开启，测试与生产关闭，避免堆栈信息外泄
    DEBUG: bool = APP_ENV == "dev"
    # 控制台日志级别：默认 INFO，排查问题时在 .env 里改成 DEBUG
    LOG_LEVEL: str = "INFO"
    # 异常栈是否保留框架内部（fastapi/sqlalchemy 等）的调用链：默认只留项目代码，
    # 需要看库内部细节时在 .env 里设 LOG_TRACEBACK_FULL=true
    LOG_TRACEBACK_FULL: bool = False

    # 服务
    HOST: str = "0.0.0.0"
    PORT: int = 9990
    SECRET_KEY: str = DEFAULT_SECRET_KEY
    ALGORITHM: str = "HS256"
    # token 6 小时过期
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 360

    # MySQL
    MYSQL_HOST: str = "127.0.0.1"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "root"
    MYSQL_PASSWORD: str = "123456"
    MYSQL_DB: str = "osinn_vben"

    # Redis
    REDIS_HOST: str = "127.0.0.1"
    REDIS_PORT: int = 6379
    REDIS_PASSWORD: str = ""
    REDIS_DB: int = 0
    # 是否启用 Redis（关闭后不会注册连接事件，redis_getter 会直接报错）
    REDIS_DB_ENABLE: bool = True

    # 是否开启定时任务调度
    APSCHEDULER_ENABLE: bool = True

    # 跨域解决
    # 详细解释：https://cloud.tencent.com/developer/article/1886114
    # 官方文档：https://fastapi.tiangolo.com/tutorial/cors/
    # 是否启用跨域
    CORS_ORIGIN_ENABLE: bool = True
    # 只允许访问的域名列表，* 代表所有；.env 里用英文逗号分隔
    ALLOW_ORIGINS: Annotated[list, NoDecode] = ["*"]
    # 是否支持携带 cookie
    ALLOW_CREDENTIALS: bool = True
    # 设置允许跨域的 http 方法，比如 get、post、put 等
    ALLOW_METHODS: Annotated[list, NoDecode] = ["*"]
    # 允许携带的 headers，可以用来鉴别来源等作用
    ALLOW_HEADERS: Annotated[list, NoDecode] = ["*"]

    @field_validator("ALLOW_ORIGINS", "ALLOW_METHODS", "ALLOW_HEADERS", mode="before")
    @classmethod
    def _split_comma_separated(cls, value):
        """把 .env 里的逗号分隔字符串转成列表。

        Args:
            value: 环境变量原值（字符串）或类默认值（已是列表）。

        Returns:
            去掉空白项后的字符串列表。
        """
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _guard_prod(self):
        """生产环境启动前安全检查，配置不合格直接拒绝启动。

        开发与测试环境不做限制，方便本地用空密码连本机容器。

        Returns:
            校验通过的配置实例自身。

        Raises:
            ValueError: 生产环境下密钥过短或仍为默认值、仍开启调试、
                数据库密码为空。
        """
        if self.APP_ENV != "prod":
            return self

        problems = []
        if len(self.SECRET_KEY) < 32 or self.SECRET_KEY == DEFAULT_SECRET_KEY:
            problems.append("SECRET_KEY 必须是长度不少于 32 位的随机串")
        if self.DEBUG:
            problems.append("DEBUG 必须为 false，生产环境不允许输出调试堆栈")
        if not self.MYSQL_PASSWORD:
            problems.append("MYSQL_PASSWORD 不能为空")
        if problems:
            raise ValueError("生产环境配置校验未通过：\n  - " + "\n  - ".join(problems))
        return self

    @property
    def is_dev(self) -> bool:
        """是否为开发环境。

        Returns:
            APP_ENV 为 dev 时返回 True。
        """
        return self.APP_ENV == "dev"

    @property
    def is_test(self) -> bool:
        """是否为测试环境。

        Returns:
            APP_ENV 为 test 时返回 True。
        """
        return self.APP_ENV == "test"

    @property
    def is_prod(self) -> bool:
        """是否为生产环境。

        Returns:
            APP_ENV 为 prod 时返回 True。
        """
        return self.APP_ENV == "prod"

    @property
    def loaded_env_files(self) -> list[str]:
        """列出实际存在的配置文件，按优先级从低到高排列。

        用于启动日志确认「到底读了哪些文件」，
        避免配置文件没被加载却毫无提示。

        Returns:
            已存在的文件路径列表；靠后的元素优先级更高。
            全部不存在时返回空列表，表示全部使用类默认值。
        """
        return [path for path in resolve_env_files() if Path(path).exists()]

    @property
    def mysql_async_url(self) -> str:
        """异步版 MySQL 连接串，供 FastAPI 请求链路使用。

        Returns:
            ``mysql+asyncmy://...?charset=utf8mb4`` 形式的 SQLAlchemy URL。
        """
        return (
            f"mysql+asyncmy://{self.MYSQL_USER}:{self.MYSQL_PASSWORD}"
            f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DB}?charset=utf8mb4"
        )

    @property
    def mysql_sync_url(self) -> str:
        """同步版 MySQL 连接串，供 APScheduler 等同步场景使用。

        Returns:
            ``mysql+pymysql://...?charset=utf8mb4`` 形式的 SQLAlchemy URL。
        """
        return (
            f"mysql+pymysql://{self.MYSQL_USER}:{self.MYSQL_PASSWORD}"
            f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DB}?charset=utf8mb4"
        )

    @property
    def redis_config(self) -> dict:
        """Redis 客户端连接参数，直接喂给 ``redis.asyncio.Redis(**...)``。

        Returns:
            含 host / port / password / decode_responses / db 的字典。
        """
        return {
            "host": self.REDIS_HOST,
            "port": self.REDIS_PORT,
            "password": self.REDIS_PASSWORD or None,
            "decode_responses": True,
            "db": self.REDIS_DB,
        }


settings = Settings()
# 用配置里的级别重建日志，覆盖模块导入时的默认 INFO
setup_logging(settings.LOG_LEVEL, trim_traceback=not settings.LOG_TRACEBACK_FULL)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

"""安全警告: 不要在生产中打开调试运行!"""
logger.info(
    f"启动环境：{settings.APP_ENV}（DEBUG={settings.DEBUG}），"
    f"加载配置文件：{settings.loaded_env_files or '无，全部使用默认值'}"
)

EVENTS = [
    "config.settings.connect_redis" if settings.REDIS_DB_ENABLE else None,
    "config.settings.run_apscheduler" if settings.APSCHEDULER_ENABLE else None,
]


@asynccontextmanager  # 装饰器将生成器函数转换为异步上下文管理器
async def lifespan(app: FastAPI):
    # uvicorn 无论用 python main.py 还是 uvicorn main:app 启动，都会在导入应用之后
    # 用 dictConfig 重建 uvicorn 的 logging 配置；这里再安装一次，保证输出仍走 loguru
    setup_logging(settings.LOG_LEVEL, trim_traceback=not settings.LOG_TRACEBACK_FULL)

    # 注册任务调度装饰器
    import apps.modules.sys.scheduler.job.registry

    # 应用程序启动时执行
    await import_modules_async(EVENTS, "全局事件", app=app, status=True)

    # --- startup ---
    async def run_init():
        from core.framework.database_config import session_factory
        try:
            async with session_factory() as db:
                await scheduler_manager.register_all_tasks(db)
        except Exception as e:
            logger.exception(f"任务调度注册失败，通常是数据库连接/表结构问题: {e}")
            raise
    await run_init()
    # yield 之前：进入上下文时执行的代码（设置/初始化）
    # yield 之后：退出上下文时执行的代码（清理/关闭）
    yield
    # 应用程序关闭时执行
    await import_modules_async(EVENTS, "全局事件", app=app, status=False)
    ip_location_service.close()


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
        rd = redis.asyncio.Redis(**settings.redis_config)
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
                await cache.get_redis_connect().close()
        except Exception as e:
            logger.warning("关闭 Redis 连接时出现异常")
            logger.error(f"关闭Redis连接异常: {e}")


# 运行 apschedule 定时任务
async def run_apscheduler(app: FastAPI, status: bool):
    if status:
        logger.info("启动 apschedule 任务调度")
        try:
            job_scheduler.init_scheduler(settings.mysql_sync_url)
        except Exception as e:
            # 关键：把真实异常（MySQL 连不上/建表失败/驱动不兼容等）打进 loguru 日志后再抛出
            logger.exception(f"APScheduler 初始化失败，通常是数据库连接问题: {e}")
            raise
    else:
        try:
            logger.info("关闭 apschedule 任务调度")
            job_scheduler.shutdown()
        except Exception as e:
            logger.warning("关闭 apschedule 任务调度失败")
            logger.error(f"关闭apschedule任务调度失败: {e}")
