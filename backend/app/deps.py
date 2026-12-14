"""依赖注入聚合点：settings、DB、当前用户、角色、可注入 chat/retriever 接缝。"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from sqlalchemy import select

from app.core import app_settings
from app.core.llm import provider_store
from app.core.roles import Role
from app.core.security import decode_token
from app.db import get_db, release_conn
from app.models import UserAccount

__all__ = [
    "Settings", "get_settings", "get_db", "CurrentUser", "get_current_user",
    "require_role", "can_view", "assert_can_view", "assert_can_view_any", "get_chat", "get_retriever",
]

# 决策层：管理员/法务/财务全局可见（与首页驾驶舱同一口径，见 api/dashboard.py）。
# 业务只看自己经手的 —— 合同看 uploader、审查记录看 created_by。
DECISION_ROLES = {Role.ADMIN.value, Role.LEGAL.value, Role.FINANCE.value}

_bearer = HTTPBearer(auto_error=True)


@dataclass
class CurrentUser:
    name: str
    role: str
    # 业务归属仍用 name；需要关联 user_account 外键时必须用稳定的主键，不能把展示名写进 int 列。
    id: int | None = None


def get_current_user(creds: HTTPAuthorizationCredentials = Depends(_bearer),
                     db: Session = Depends(get_db)) -> CurrentUser:
    """验签 → **再回库确认这个人还在、角色是什么**。

    为什么不只信 token：JWT 签发即 8 小时有效，没有 refresh、没有吊销名单。只认 token 的话，

    * 账号删了/停了，他手里那枚还能用满 8 小时；
    * 角色降了（用户中心把 admin 撤成普通用户、本系统把法务改成业务），也要等 8 小时才生效
      —— 而这两件事恰恰是"出事了要立刻止血"的场景。

    代价是每个请求多一次主键查（``user_account.name`` 有唯一索引），换来的是删行即吊销、
    改角色即生效。库里的角色是权威，token 里的 role 只当历史记录看。
    """
    try:
        payload = decode_token(creds.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效或过期的令牌") from exc
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌缺少必要声明")
    account = db.execute(select(UserAccount).where(UserAccount.name == sub)).scalar_one_or_none()
    if account is None:
        # 401 而不是 403：让前端按"会话失效"处理，把人干净地送回登录，而不是留在一个
        # 处处报错的界面里（会话过期那条提示语已经写好了怎么回来）。
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号已不存在，请重新登录")
    # 把「这次请求是谁」+ provider 覆盖快照挂进上下文，供 provider_store 在走 AI 网关时按人取 key。
    # 走 contextvar 而不是穿参数：LLMClient 在 13 处被构造，散在 extractor / rules /
    # agent / multimodal 里，那些函数本身跟用户无关，穿下去要改一遍全链路。
    provider_store.set_current_user(
        account.external_user_id,
        db,
        identity_source=account.identity_source,
        canonical_employee_no=account.canonical_employee_no,
    )
    # 界面上改的运行时开关（agent_mode / 法宝 / OCR…）在这里跟上：每个认证请求刷一次，
    # 于是别的副本在它的下一个请求就看到新值——不需要轮询，也不需要副本间通信。
    app_settings.refresh(db)
    # 鉴权这两次查询会把事务开着，而它开在**每一个**请求的最前面 —— 长审查就此带着一个
    # 打开的事务跑几十秒到两分钟，90 秒后被服务端掐断（见 db.release_conn）。这里读完就还。
    release_conn(db)
    return CurrentUser(name=account.name, role=account.role, id=account.id)


def require_role(*roles: object):
    allowed = {getattr(r, "value", r) for r in roles}

    def _dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无此操作权限")
        return user

    return _dep


def can_view(owner: str | None, user: CurrentUser) -> bool:
    """这个人能不能看这条（合同的 uploader / 审查记录的 created_by）。"""
    return user.role in DECISION_ROLES or (owner is not None and owner == user.name)


def assert_can_view_any(owners: "Iterable[str | None]", user: CurrentUser) -> None:
    """多归属人版：任一匹配即可。

    审查记录有两个归属人——**跑审查的人**和**合同的上传人**。法务替业务跑一遍审查，
    业务本人也该看得到自己合同的结果，所以不能只认 created_by。
    """
    if user.role in DECISION_ROLES or any(o and o == user.name for o in owners):
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                        detail="无权查看该记录（仅本人或管理员/法务/财务）")


def assert_can_view(owner: str | None, user: CurrentUser) -> None:
    """不能看就 403。**读接口原先只验登录**（谁都能按 id 翻别人的合同全文），这是补上的那道闸。

    与删除权限同一口径（api/contracts.py、api/review_history.py 里的 `_can_delete`）。
    """
    if not can_view(owner, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="无权查看该记录（仅本人或管理员/法务/财务）")


def get_chat():
    """LLM chat 函数注入点。默认 None=走真实分级路由；测试/离线可覆盖为 stub。"""
    return None


def get_retriever(db: Session = Depends(get_db)):
    """常法检索器（按方言 + 嵌入器自动选最合适的实现）：

    - postgres + pgvector + sentence_transformers → PgVectorRetriever(BGE)（生产语义检索）
    - postgres + pgvector，无 BGE → PgVectorRetriever(HashEmbedder)（生产快通道）
    - sqlite（dev）→ InMemoryRetriever（pgvector cosine_distance 在 sqlite 不工作）+
      读 LawChunk.embedding 直接复用落库向量；进程级缓存避免每次审查重 load
    - 法条库为空 / 不可用 → None（reviewer 走 _review_fallback，零行为变化）
    """
    try:
        from sqlalchemy import func, select

        from app.models import LawChunk

        if db.execute(select(func.count()).select_from(LawChunk)).scalar_one() == 0:
            release_conn(db)
            return None

        # 嵌入器选择：经共享工厂 BGE 优先（语义质量），未装则 HashEmbedder（与入库一致。
        # 与 law_kb 灌库同一选择逻辑，保证"入库向量 = 检索查询向量"嵌入器一致）
        from app.core.legal.embedder_factory import default_embedder
        embedder = default_embedder()

        # 方言判定：postgres → PgVectorRetriever；其他（sqlite）→ InMemoryRetriever
        dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
        if dialect == "postgresql":
            from app.core.legal.retriever import PgVectorRetriever
            retriever = PgVectorRetriever(db, embedder)
            release_conn(db)
            return retriever

        # sqlite/dev：进程缓存的 InMemoryRetriever（13MB ≪ 一次重 load 的成本）
        from app.core.legal.retriever_cache import get_or_build
        retriever = get_or_build(db, embedder)
        release_conn(db)
        return retriever
    except Exception as exc:  # noqa: BLE001
        # 静默吞异常会让 prod 无法定位 retriever 为何没起来（sentence_transformers 装但模型
        # 拉不到 / pgvector schema 不一致 / DB session 半失效）—— warning 出来。
        import logging as _lg
        _lg.getLogger(__name__).warning("get_retriever 失败，常法降级 ungrounded：%s", exc, exc_info=True)
        return None
