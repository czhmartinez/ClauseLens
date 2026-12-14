"""审计、评测、用户表（audit_log / eval_case / eval_run / user_account）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(server_default=func.now())
    user_id: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str | None] = mapped_column(String(32))            # review|copilot|rule_change|route|...
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contract.id"))
    action: Mapped[str | None] = mapped_column(String(64))
    ai_or_human: Mapped[str | None] = mapped_column(String(8))      # ai|human
    verdict: Mapped[dict | None] = mapped_column(JSONType)
    basis: Mapped[dict | None] = mapped_column(JSONType)            # rule_id / chunk_id / 原文片段
    model: Mapped[str | None] = mapped_column(String(64))
    route: Mapped[str | None] = mapped_column(String(32))
    override: Mapped[dict | None] = mapped_column(JSONType)
    # P1.6 不可篡改哈希链：prev_hash=上一条 content_hash，content_hash=sha256(prev+canonical payload)。
    # 任意一行被改/删 → 其后所有 content_hash 链式失效，校验函数可定位篡改点。
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)


class EvalCase(Base):
    """评测金标准（T9.1 灌数）。结构在 T0.2 建好。"""

    __tablename__ = "eval_case"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ctype: Mapped[str | None] = mapped_column(String(128))
    contract_text: Mapped[str] = mapped_column(Text, nullable=False)
    gold_internal: Mapped[dict | None] = mapped_column(JSONType)    # 应命中的内规违反
    gold_legal: Mapped[dict | None] = mapped_column(JSONType)       # 应识别的常法风险
    gold_basis: Mapped[dict | None] = mapped_column(JSONType)       # 正确法条依据
    tags: Mapped[list | None] = mapped_column(JSONType)


class EvalRun(Base):
    __tablename__ = "eval_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now())
    version: Mapped[str | None] = mapped_column(String(32))
    metrics: Mapped[dict | None] = mapped_column(JSONType)          # Q1..Q8 指标报告


class UserAccount(Base):
    __tablename__ = "user_account"
    __table_args__ = (
        UniqueConstraint("identity_source", "external_user_id", name="uq_user_account_identity_source_external_user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)   # 业务|法务|财务|管理员
    password_hash: Mapped[str | None] = mapped_column(String(256))  # T0.5 鉴权填充
    identity_source: Mapped[str | None] = mapped_column(String(16))
    external_user_id: Mapped[str | None] = mapped_column(String(128))
    # 用户中心的工号口径（抽不到工号时上游会回落成 userid）。只做对账用 —— AI 网关
    # 按它记账算额度，连接键仍是 external_user_id。不加唯一约束：那是上游的保证，
    # 上游回落逻辑一变这里就会在登录时 500。NULL = 那个人还没再登录过。
    employee_no: Mapped[str | None] = mapped_column(String(64))
    canonical_employee_no: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ProviderOverride(Base):
    """管理员在 /settings 页面改的 provider 覆盖值。**环境变量仍是默认**。

    某列为 NULL = 这一项不覆盖，用环境变量那个。所以没写过这张表的环境行为完全不变，
    也不需要往里塞初始数据。

    2026-09-02 删过一次热改层（0016 建 app_kv、0017 当天 drop），当时理由是「落盘要挂
    PVC，backend 有状态」。这次不落盘、走 PG，那条不成立。

    ``is_external`` 不在这里：脱敏逻辑按原有的来，不给界面放开。
    """

    __tablename__ = "provider_override"

    # 档位名（local / domestic / frontier / adversarial）就是主键：一档最多一条
    tier: Mapped[str] = mapped_column(String(32), primary_key=True)
    base_url: Mapped[str | None] = mapped_column(String(512))
    model: Mapped[str | None] = mapped_column(String(128))
    api_key: Mapped[str | None] = mapped_column(String(512))
    api_style: Mapped[str | None] = mapped_column(String(16))
    timeout_seconds: Mapped[float | None] = mapped_column(Float)
    max_retries: Mapped[int | None] = mapped_column(Integer)
    no_cache: Mapped[bool | None] = mapped_column(Boolean)
    enabled: Mapped[bool | None] = mapped_column(Boolean)
    # 走不走 AI 网关的**显式**开关，不从 base_url 猜 —— 猜的话网关换地址、或者起第二个
    # 网关时会静默判错。为 true 时 api_key 由后端按当前用户取，界面上那栏置灰。
    use_gateway_key: Mapped[bool | None] = mapped_column(Boolean)
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AppSetting(Base):
    """管理员在 /settings 页面改的**全局运行时开关**（agent_mode / 法宝 / OCR / 对抗复核…）。

    一行一个开关，**环境变量仍是默认值**：这张表里没有的键就用环境变量那个，所以没写过
    它的环境行为完全不变，也不需要塞初始数据。值统一存字符串（bool 存 "true"/"false"），
    按 ``core/app_settings.OVERRIDABLE`` 里声明的类型解回来 —— 这些开关只有 bool 和一个
    枚举字符串，为它们上 JSONB 只会换来"None 落成 JSON 'null' 字符串"那个老坑。

    **``COMPLIANT_TIER`` 不在可覆盖名单里**：涉密/海外敏感发去哪一档是红线2 的信任锚，
    不该能在网页上点两下改掉，它继续只认环境变量。

    历史：2026-09-02 曾把整层热改删掉（0016 建 app_kv、0017 drop），理由是「落盘要挂 PVC、
    backend 有状态」+「生产从没用过」。这次不落盘、走 PG（同 provider_override 的路子），
    第一条不成立；接了 AI 网关和法宝之后开关要真的试，第二条也失效了。
    """

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(256))
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
