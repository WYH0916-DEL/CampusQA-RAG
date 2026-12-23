"""预置账号的 Argon2id 密码哈希和有界校验。"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from argon2 import PasswordHasher, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.profiles import RFC_9106_LOW_MEMORY

_HASHER = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)
# 随机输入生成的占位哈希，与预置密码使用相同的 Argon2id 参数。
_DUMMY_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$4/+1CrwHCDvPLXLWC5c20Q"
    "$mW3pbpidSTzi/+p1Ynydr8bsNQX03kiD4UCNKkXjjw8"
)
_CHECK_WORKERS = 2
_CHECK_QUEUE_SIZE = 8
_CHECK_CAPACITY = BoundedSemaphore(_CHECK_WORKERS + _CHECK_QUEUE_SIZE)
_CHECK_EXECUTOR = ThreadPoolExecutor(max_workers=_CHECK_WORKERS, thread_name_prefix="argon2")


class PasswordCheckUnavailable(RuntimeError):
    """密码校验暂时无法完成。"""


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def _check_password(password: str, password_hash: str | None) -> bool:
    try:
        encoded_password = password.encode("utf-8")
    except UnicodeEncodeError:
        encoded_password = b""
        password_hash = None

    if password_hash is not None and password_hash.startswith("$argon2id$"):
        try:
            parameters = extract_parameters(password_hash)
            # 单次校验的资源也需受限，以免损坏的存储值突破工作线程上限。
            if (
                parameters.memory_cost <= RFC_9106_LOW_MEMORY.memory_cost
                and parameters.time_cost <= RFC_9106_LOW_MEMORY.time_cost
                and parameters.parallelism <= RFC_9106_LOW_MEMORY.parallelism
            ):
                return _HASHER.verify(password_hash, encoded_password)
        except VerifyMismatchError:
            return False
        except (InvalidHashError, VerificationError, UnicodeEncodeError):
            # 无法读取的数据库哈希经历同一次占位校验。
            pass

    try:
        _HASHER.verify(_DUMMY_HASH, encoded_password)
    except VerifyMismatchError:
        pass
    except (InvalidHashError, VerificationError):
        raise PasswordCheckUnavailable("Password verification unavailable") from None
    return False


def _consume_exception(future: asyncio.Future[bool]) -> None:
    if not future.cancelled():
        future.exception()


async def verify_password(password: str, password_hash: str | None) -> bool:
    if not _CHECK_CAPACITY.acquire(blocking=False):
        raise PasswordCheckUnavailable("Password verification capacity reached")
    try:
        job = _CHECK_EXECUTOR.submit(_check_password, password, password_hash)
    except RuntimeError:
        _CHECK_CAPACITY.release()
        raise PasswordCheckUnavailable("Password verification unavailable") from None

    job.add_done_callback(lambda _: _CHECK_CAPACITY.release())
    result = asyncio.wrap_future(job)
    result.add_done_callback(_consume_exception)
    # 请求取消后，正在运行或排队的校验仍占用原来的额度，直到工作结束。
    return await asyncio.shield(result)
