"""同一合同互斥 + 全站重活排队（Redis，跨副本可见）。

合同锁
    ``SET key NX EX``：谁先写上谁持有，TTL 到期自动消失。拿不到立刻 409，不排队。
    释放按 token 比对再删。落库前再 ``GET`` 一次，锁已易主则丢弃本次结果，避免
    挂死请求在 TTL 之后把别人的审查盖掉。

重活闸（审查 / OCR / 提炼 / 副驾 / 起草）
    全站最多 4 个同时跑，第 5 个排队。编号槽 ``SET NX EX``，进程崩了 TTL 回收。
    本 Pod 的 OCR 仍另有进程内 2 份上限（内存）；跨 Pod 靠这把闸不会叠到 8 份。

Redis 是协调服务的唯一真相
    本模块不保留进程内降级锁。Redis 缺失或不可达时，调用方必须拒绝新的重活；否则多
    副本会把“同一合同互斥”和“全站最多 4 个重活”静默退化成每个 Pod 各算各的。
    连接失败后 5 秒再尝试连接，期间直接报协调服务不可用。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging
import threading
import time
import uuid

log = logging.getLogger(__name__)

TTL_SECONDS = 15 * 60
HEAVY_MAX = 4
HEAVY_TTL = TTL_SECONDS
HEAVY_WAIT = 10 * 60
HEAVY_POLL = 0.2
REDIS_RETRY_AFTER = 5.0
_LOCK_KEY = "contract_review:lock:{id}"
_HEAVY_KEY = "contract_review:heavy:{i}"

_RELEASE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
  return redis.call("del", KEYS[1])
else
  return 0
end
"""


def _require_ttl(ttl: int) -> None:
    if int(ttl) <= 0:
        raise ValueError("审查锁必须带 TTL（集群 Redis noeviction，不带 TTL 会把实例写满）")


class ContractBusy(Exception):
    """该合同已有一场审查在跑。"""

    def __init__(self, contract_id: int) -> None:
        self.contract_id = contract_id
        super().__init__(f"该合同正在审查中（id={contract_id}），请稍后再试")


class HeavyBusy(Exception):
    """重活闸排队超时。"""

    def __init__(self) -> None:
        super().__init__("当前处理较多，请稍后再试")


class CoordinationUnavailable(Exception):
    """Redis 协调服务不可用，重活必须失败关闭而不是退回本 Pod 内存锁。"""

    def __init__(self, detail: str = "协调服务暂不可用，请稍后重试") -> None:
        super().__init__(detail)


class LockLost(Exception):
    """持锁期间 TTL 到期被抢走，本次结果不得落库。"""

    def __init__(self, contract_id: int) -> None:
        self.contract_id = contract_id
        super().__init__(f"该合同审查已超时被其他请求接走（id={contract_id}），本次结果未落库，请重试")


class RedisStore:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(
            url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1,
        )

    def try_set(self, key: str, token: str, ttl: int) -> bool:
        _require_ttl(ttl)
        return bool(self._r.set(key, token, nx=True, ex=int(ttl)))

    def delete_if_token(self, key: str, token: str) -> None:
        self._r.eval(_RELEASE_LUA, 1, key, token)

    def get(self, key: str) -> str | None:
        val = self._r.get(key)
        return str(val) if val is not None else None

    def force_expire(self, key: str) -> None:  # pragma: no cover - 测试替身覆盖 Redis 客户端
        self._r.expire(key, 0)

    def ping(self) -> None:
        self._r.ping()

_redis: RedisStore | None = None
_redis_fail_until = 0.0
_mu = threading.Lock()


def _redis_url() -> str:
    try:
        from app.config import get_settings
        url = (get_settings().redis_url or "").strip()
    except Exception:  # noqa: BLE001
        return ""
    if not url or "__FILL_ME__" in url:
        raise CoordinationUnavailable("协调服务未配置：请设置 REDIS_URL")
    return url


def _drop_redis() -> None:
    global _redis, _redis_fail_until
    _redis = None
    _redis_fail_until = time.monotonic() + REDIS_RETRY_AFTER


def get_store():
    """取得 Redis 协调存储；不可用时失败关闭，绝不退回进程内锁。"""
    global _redis
    url = _redis_url()
    with _mu:
        if _redis is not None:
            return _redis
        if time.monotonic() < _redis_fail_until:
            raise CoordinationUnavailable()
        try:
            store = RedisStore(url)
            store.ping()
            _redis = store
            return store
        except Exception as exc:  # noqa: BLE001
            _drop_redis()
            log.warning("Redis 协调服务不可用，%ss 后重试：%s", int(REDIS_RETRY_AFTER), exc)
            raise CoordinationUnavailable() from exc


def _call(op):
    store = get_store()
    try:
        return op(store)
    except Exception as exc:
        log.warning("Redis 协调操作失败，丢掉客户端并失败关闭", exc_info=True)
        with _mu:
            _drop_redis()
        raise CoordinationUnavailable() from exc


def reset_lock_store() -> None:
    """测试用：丢掉 Redis 客户端缓存。"""
    global _redis, _redis_fail_until
    with _mu:
        _redis = None
        _redis_fail_until = 0.0


def lock_key(contract_id: int) -> str:
    return _LOCK_KEY.format(id=contract_id)


def is_contract_work_running(contract_id: int, token: str | None) -> bool:
    """持久化进度只在对应持锁任务仍存活时有效。"""
    return bool(token) and _call(lambda s: s.get(lock_key(contract_id))) == token


def heavy_key(i: int) -> str:
    return _HEAVY_KEY.format(i=i)


class ContractLock:
    """``with ContractLock(id):`` 或 ``acquire()`` / ``release()``。非阻塞。"""

    def __init__(self, contract_id: int) -> None:
        self.contract_id = contract_id
        self.token: str | None = None

    @traced
    def acquire(self) -> bool:
        if self.token:
            return True
        token = uuid.uuid4().hex
        if _call(lambda s: s.try_set(lock_key(self.contract_id), token, TTL_SECONDS)):
            self.token = token
            return True
        return False

    @traced
    def release(self) -> None:
        if not self.token:
            return
        token, self.token = self.token, None
        try:
            _call(lambda s: s.delete_if_token(lock_key(self.contract_id), token))
        except CoordinationUnavailable:
            # 释放失败只能等 Redis 上的 TTL 回收；不能覆盖调用方原始异常。
            log.warning("合同锁释放失败，等待 TTL 回收 id=%s", self.contract_id, exc_info=True)

    @traced
    def still_held(self) -> bool:
        """落库前再确认；协调服务失联时抛错，禁止把结果写入。"""
        if not self.token:
            return False
        cur = _call(lambda s: s.get(lock_key(self.contract_id)))
        if cur is None:
            return False
        return cur == self.token

    def __enter__(self) -> "ContractLock":
        if not self.acquire():
            raise ContractBusy(self.contract_id)
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class HeavySlot:
    """全站最多 4 个重活。拿不到就短睡重试，超时 ``HeavyBusy``。"""

    def __init__(self) -> None:
        self.token: str | None = None
        self.idx: int | None = None

    @traced
    def acquire(self, timeout: float = HEAVY_WAIT) -> bool:
        if self.token:
            return True
        token = uuid.uuid4().hex
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            for i in range(HEAVY_MAX):
                key = heavy_key(i)
                if _call(lambda s, k=key: s.try_set(k, token, HEAVY_TTL)):
                    self.token, self.idx = token, i
                    return True
            if time.monotonic() >= deadline:
                raise HeavyBusy()
            time.sleep(HEAVY_POLL)

    @traced
    def release(self) -> None:
        if self.token is None or self.idx is None:
            return
        token, idx = self.token, self.idx
        self.token, self.idx = None, None
        try:
            _call(lambda s: s.delete_if_token(heavy_key(idx), token))
        except CoordinationUnavailable:
            # 释放失败只能等 Redis 上的 TTL 回收；不能覆盖调用方原始异常。
            log.warning("重活槽释放失败，等待 TTL 回收 slot=%s", idx, exc_info=True)

    def __enter__(self) -> "HeavySlot":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class ContractWork:
    """同一合同互斥（可选）+ 重活闸。"""

    def __init__(self, contract_id: int | None = None, *, exclusive: bool = True) -> None:
        self.contract_id = contract_id
        self.lock = ContractLock(contract_id) if (exclusive and contract_id is not None) else None
        self.slot = HeavySlot()

    @traced
    def acquire(self) -> bool:
        if self.lock and not self.lock.acquire():
            return False
        try:
            self.slot.acquire()
        except Exception:
            if self.lock:
                self.lock.release()
            raise
        return True

    @traced
    def release(self) -> None:
        self.slot.release()
        if self.lock:
            self.lock.release()

    @traced
    def still_held(self) -> bool:
        return self.lock is None or self.lock.still_held()

    def __enter__(self) -> "ContractWork":
        if not self.acquire():
            raise ContractBusy(self.contract_id or 0)
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
