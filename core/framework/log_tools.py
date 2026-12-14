"""日志配置：控制台 + 按天滚动的 info / error 文件，统一格式并收敛异常栈。

输出格式与 ai-agent-hub 后端保持一致：``时间 | 级别 | 模块 | 消息``，
"""
import inspect
import logging
import os
import sys
import time
import types

from loguru import logger

"""项目根目录"""
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
"""日志目录"""
LOG_PATH = os.path.join(BASE_DIR, "logs")

# 统一格式：时间 | 级别 | 模块:函数:行号 | 消息
LOG_FORMAT = "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}"

# 显式声明对外导出的名字：logger 是从 loguru 转出的对象，
# 有了 __all__，PyCharm 的自动导入才会把 core.framework.log_tools.logger 作为候选
__all__ = ["logger", "setup_logging", "InterceptHandler", "BASE_DIR", "LOG_PATH", "LOG_FORMAT"]

# 是否把 traceback 裁到只剩项目代码；False 时输出框架的完整栈（排查库内部问题用）
TRIM_TRACEBACK = True

# 已经由 loguru 记录过的异常（id -> 时间戳），用来丢掉 uvicorn/starlette 重复打的同一份堆栈
_LOGGED_EXCEPTIONS: dict[int, float] = {}
_DEDUP_TTL = 5.0
_DEDUP_MAX = 64


def _remember_exception(value: BaseException) -> None:
    """记住刚记录过的异常，供后续判断是否是同一条重复日志。

    Args:
        value: 已经输出过的异常对象。
    """
    now = time.monotonic()
    for key in [k for k, ts in _LOGGED_EXCEPTIONS.items() if now - ts > _DEDUP_TTL]:
        _LOGGED_EXCEPTIONS.pop(key, None)
    _LOGGED_EXCEPTIONS[id(value)] = now
    while len(_LOGGED_EXCEPTIONS) > _DEDUP_MAX:
        _LOGGED_EXCEPTIONS.pop(next(iter(_LOGGED_EXCEPTIONS)))


def _is_duplicate(exc_info) -> bool:
    """判断标准库日志里的异常是否刚被记录过（同一次异常被两层框架各打一遍）。

    Args:
        exc_info: 标准库 LogRecord.exc_info 三元组。

    Returns:
        是重复异常时返回 True，该条日志应当丢弃。
    """
    if not exc_info or len(exc_info) < 2 or exc_info[1] is None:
        return False
    ts = _LOGGED_EXCEPTIONS.get(id(exc_info[1]))
    return ts is not None and time.monotonic() - ts <= _DEDUP_TTL

# 噪声大户：第三方库的 DEBUG 会盖住业务异常，统一抬到 WARNING
NOISY_LOGGERS = {
    "sqlalchemy.pool": logging.WARNING,
    "aiomysql": logging.WARNING,
    "asyncmy": logging.WARNING,
    "pymysql": logging.WARNING,
    "watchfiles": logging.WARNING,
    "multipart": logging.WARNING,
    "httpx": logging.WARNING,
    "asyncio": logging.WARNING,
}


def _is_project_file(filename: str) -> bool:
    """判断某个栈帧文件是否属于本项目代码。

    Args:
        filename: 栈帧对应的源文件路径。

    Returns:
        文件位于项目根目录内且不在虚拟环境里时返回 True。
    """
    if not filename.startswith(str(BASE_DIR)):
        return False
    return ".venv" not in filename and "site-packages" not in filename


def _trim_traceback(tb, drop_if_empty: bool = False):
    """裁掉 traceback 里第三方库的栈帧，只留项目内的调用链。

    Args:
        tb: 原始 traceback 链。
        drop_if_empty: 整条链没有项目帧时是否直接丢弃（用于因果链）。

    Returns:
        重建后的 traceback；无需裁剪或应当保留原样时返回原对象。
    """
    frames = []
    current = tb
    while current is not None:
        frames.append(current)
        current = current.tb_next

    kept = [item for item in frames if _is_project_file(item.tb_frame.f_code.co_filename)]
    if not kept:
        return None if drop_if_empty else tb
    if len(kept) == len(frames):
        return tb

    # TracebackType 只能从尾向前串起来
    trimmed = None
    for item in reversed(kept):
        trimmed = types.TracebackType(trimmed, item.tb_frame, item.tb_lasti, item.tb_lineno)
    return trimmed


def _trim_exception(exc: BaseException) -> None:
    """把异常及其因果链的 traceback 裁成只看项目代码。

    SQLAlchemy、anyio、starlette 的一层套一层调用会把真正出错的那三五行埋掉，
    因此主异常保留项目帧，纯库内部引发的因果异常只保留类型和消息。

    Args:
        exc: 需要裁剪的异常对象。
    """
    seen = set()
    current = exc
    first = True
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        current.__traceback__ = _trim_traceback(current.__traceback__, drop_if_empty=not first)
        first = False
        current = current.__cause__ or current.__context__


def _patch_record(record: dict) -> None:
    """loguru 记录生成后、格式化之前，裁剪异常的 traceback。

    Args:
        record: loguru 的日志记录，直接原地修改。
    """
    if not TRIM_TRACEBACK:
        return
    exception = record["exception"]
    if exception is None or exception.value is None:
        return
    _trim_exception(exception.value)
    record["exception"] = exception._replace(traceback=exception.value.__traceback__)
    _remember_exception(exception.value)


class InterceptHandler(logging.Handler):
    """把标准库 logging（uvicorn、SQLAlchemy 等）的记录转交 loguru 输出。"""

    def emit(self, record: logging.LogRecord):
        """将一条标准库日志按等价级别写入 loguru。

        Args:
            record: 标准库产生的日志记录。
        """
        # 同一个异常已经由全局异常处理器打过，uvicorn 的 "Exception in ASGI application"
        # 不再重复输出一份完整堆栈
        if _is_duplicate(record.exc_info):
            return
        # 级别名对不上时（自定义级别）直接用数值
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def _install_stdlib_handler():
    """让 uvicorn 等标准库日志并入 loguru，并压低第三方库的日志级别。"""
    handler = InterceptHandler()
    # force=True 覆盖 uvicorn 已经装好的 handler，避免同一条日志打印两遍
    logging.basicConfig(handlers=[handler], level=0, force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        std_logger = logging.getLogger(name)
        std_logger.handlers = [handler]
        std_logger.propagate = False
    for name, level in NOISY_LOGGERS.items():
        logging.getLogger(name).setLevel(level)
    # 给 sqlalchemy 挂一个空 handler：echo=True 时它就不会再塞自己的 StreamHandler，
    # SQL 记录统一经 root 汇进 loguru，同一条 SQL 不会打印两遍
    logging.getLogger("sqlalchemy").handlers = [logging.NullHandler()]


def setup_logging(level: str | None = None, trim_traceback: bool | None = None):
    """搭建日志输出，可重复调用（每次重建，不会叠加 handler）。

    Args:
        level: 控制台日志级别，优先级为 入参 > 环境变量 LOG_LEVEL > INFO。
        trim_traceback: 是否把 traceback 裁到只剩项目代码，
            为 None 时读环境变量 LOG_TRACEBACK_FULL（true 表示保留完整栈）。
    """
    global TRIM_TRACEBACK
    if trim_traceback is None:
        full = (os.getenv("LOG_TRACEBACK_FULL") or "").strip().lower()
        trim_traceback = full not in ("1", "true", "yes", "on")
    TRIM_TRACEBACK = trim_traceback

    level = (level or os.getenv("LOG_LEVEL") or "INFO").upper()
    os.makedirs(LOG_PATH, exist_ok=True)

    logger.remove()
    # 每条日志在格式化前裁剪 traceback，只显示项目内的调用链
    logger.configure(patcher=_patch_record)

    logger.add(
        sys.stdout,
        level=level,
        format=LOG_FORMAT,
        colorize=sys.stdout.isatty(),
        backtrace=False,
        diagnose=False,
    )

    # 常规日志：只收 ERROR 以下，按天滚动，保留 3 天
    logger.add(
        os.path.join(LOG_PATH, "info_{time:YYYY-MM-DD}.log"),
        level="INFO",
        format=LOG_FORMAT,
        encoding="utf-8",
        rotation="00:00",
        retention="3 days",
        enqueue=True,
        backtrace=False,
        diagnose=False,
        filter=lambda record: record["level"].no < logging.ERROR,
    )

    # 异常日志：只收 ERROR 及以上，保留 7 天，排障只看这一个文件
    logger.add(
        os.path.join(LOG_PATH, "error_{time:YYYY-MM-DD}.log"),
        level="ERROR",
        format=LOG_FORMAT,
        encoding="utf-8",
        rotation="00:00",
        retention="7 days",
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )

    _install_stdlib_handler()

    # SQL 语句跟着控制台级别走：只有 LOG_LEVEL=DEBUG 时才放出来，
    engine_logger = logging.getLogger("sqlalchemy.engine")
    engine_logger.handlers = []
    engine_logger.propagate = True
    engine_logger.setLevel(logging.DEBUG if level == "DEBUG" else logging.WARNING)


setup_logging()
