"""数据库会话提供者。engine 在导入时创建（惰性连接），get_db 作 FastAPI 依赖。"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

# pool_pre_ping：检出前先 ping，丢弃已被服务端断开的连接（托管 PG / 池化器空闲断连常见）。
# pool_recycle：连接最长存活秒数，主动回收陈旧连接，配合 pre_ping 双保险。
_url = get_settings().database_url

# QueuePool 参数只对 postgres 给：sqlite 走 SingletonThreadPool，喂它 max_overflow 会 TypeError。
#
# 为什么是 20+20：一次审查在 DB 上只有几次短读（规则、法条、落库），连接不再被 LLM 阶段
# 占着（见 release_conn），所以 40 个连接够二十几个人同时用，还留了余量给 SSE 另开的会话。
# 也不该再往大调：生产走的是 PgBouncer（`pg-pooler-rw`，transaction 模式，我们这个
# user+db 的 server 池是 20/实例 × 2 实例），应用侧开再多客户端连接也只是排在池化器门口。
# pool_timeout=60：池子真被占满时多等一会儿（默认 30s），排队总比直接 500 好。
_pool_opts = (
    {"pool_size": 20, "max_overflow": 20, "pool_timeout": 60}
    if _url.startswith("postgresql") else {}
)
engine = create_engine(_url, pool_pre_ping=True, pool_recycle=280, future=True, **_pool_opts)
SessionLocal = sessionmaker(
    bind=engine, autoflush=False, expire_on_commit=False, class_=Session
)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        # 兜底复位：长事务（如 LLM 调用期间）被 Neon idle-in-transaction 超时断连后，
        # 会话可能停在 failed/悬空事务态；不显式 rollback，端点内后续 commit 会
        # PendingRollbackError 变 500。回滚是幂等的（无事务时为空操作）。
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 - 连接已死时 rollback 也可能抛，不能让 close 再炸
            pass
        db.close()


def release_conn(db: Session) -> None:
    """结束当前事务、把连接还回池子。**每次进入长时间 LLM 阶段之前调。**

    不调的后果是实打实的，不是理论问题。生产（`pg-pooler-rw` → CNPG PG 15）实测：

        idle_in_transaction_session_timeout = 90s
        statement_timeout                   = 1min
        PgBouncer pool_mode                 = transaction, default_pool_size = 20

    而 `get_current_user` 一开口就查 user_account，事务从鉴权那一刻就开着；审查在 LLM
    阶段能跑 80 秒（常法实测 79.7s）到 140 秒（对抗复核实测 131.7s）。事务一直开着就是：

    1. **90 秒后服务端把会话掐掉** —— LLM 白跑完，最后落库那一下才报错，结果全丢
       （`get_db` 里那个兜底 rollback 只是不让它连环 500，救不回这次审查）；
    2. transaction 模式下一个开着的事务**钉住一个 server 连接**，那 90 秒里占着我们这个
       user+db 仅有的 20 个槽之一 —— 并发一上来大家一起排队；
    3. 应用侧连接池也被同样地占着（这才是"7 个人就撑满"的真正原因，不是池子太小）。

    commit 会结束事务并把连接交还（`expire_on_commit=False`，已加载的 ORM 对象照旧能用；
    后面再查库自然开一个新事务）。读多写少的位置调它等于纯释放；有挂起的写时会一并提交，
    所以只在"这些写本来就该落"的边界上调。
    """
    db.commit()


def new_session_like(db: Session) -> Session:
    """按同一个 engine 另开一个**独立会话**。

    给 SSE 生成器用：注入的请求级会话在 response body 被消费之前就已经清理了
    （FastAPI ≥0.106 的 yield 依赖在响应发送前退出），生成器里再拿它写库是在赌
    "Session close 之后还能用"这个实现细节。走 ``db.get_bind()`` 而不是全局
    ``SessionLocal``，测试里覆盖了 get_db 的 sqlite engine 也照样跟着走。
    """
    return Session(bind=db.get_bind())
