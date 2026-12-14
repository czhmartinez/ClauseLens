"""Route model requests according to sensitivity and deployment configuration.

Sensitive records may use only the configured eligible provider. Deployment
owners must verify that the provider is approved to receive the data before
enabling it. This module routes requests; it does not establish that approval.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.config import ProviderConfig, Settings, get_settings


class Sensitivity(str, Enum):
    GENERAL = "一般国内"
    TRADE_SECRET = "含商业秘密"
    CLASSIFIED = "涉密"
    OVERSEAS_SENSITIVE = "海外敏感"


class RouteTier(str, Enum):
    LOCAL = "local"
    DOMESTIC = "domestic"
    FRONTIER = "frontier"


# 红线2：这两类敏感度——只走「合规端点」（compliant_tier 指定，默认 domestic=DeepSeek），不放行其他外部端点。
COMPLIANT_ONLY: frozenset[Sensitivity] = frozenset(
    {Sensitivity.CLASSIFIED, Sensitivity.OVERSEAS_SENSITIVE}
)
# 兼容旧引用（守护测试/历史代码 import LOCAL_ONLY）。
LOCAL_ONLY = COMPLIANT_ONLY


class RoutingViolation(RuntimeError):
    """敏感合同被路由到外部 provider —— 触发即阻断（红线2 守护）。"""


@dataclass(frozen=True)
class RouteDecision:
    sensitivity: Sensitivity
    tier: RouteTier
    requires_redaction: bool
    allow_external: bool
    reason: str


def route(sensitivity: Sensitivity, settings: Settings | None = None) -> RouteDecision:
    """按敏感度决定路由层级。仅决策，不取 provider（取用见 select_provider）。"""
    settings = settings or get_settings()

    if sensitivity in COMPLIANT_ONLY:
        tier = RouteTier(settings.compliant_tier)
        return RouteDecision(
            sensitivity, tier,
            requires_redaction=False, allow_external=True,
            # 别在文案里写死是哪家：合规端点是**配置**（`COMPLIANT_TIER` 指哪一档），
            # 2026-07 是签了保密协议的 DeepSeek，后续换成内部子部署的模型也是改这一个配置。
            # 硬编码厂商名的话，换完这句话就开始说谎，而它会进审计和响应。
            reason=f"涉密/海外敏感：只走合规端点（{settings.compliant_tier} 档，红线2）",
        )

    if sensitivity == Sensitivity.TRADE_SECRET:
        if settings.trade_secret_allow_redacted_domestic:
            return RouteDecision(
                sensitivity, RouteTier.DOMESTIC,
                requires_redaction=True, allow_external=True,
                reason="含商业秘密：脱敏后可走国产 API",
            )
        return RouteDecision(
            sensitivity, RouteTier(settings.compliant_tier),
            requires_redaction=False, allow_external=True,
            reason=f"含商业秘密：默认走合规端点（{settings.compliant_tier}）",
        )

    # 一般国内合同 → 国产 API 主力
    return RouteDecision(
        sensitivity, RouteTier.DOMESTIC,
        requires_redaction=False, allow_external=True,
        reason="一般国内：国产 API 主力",
    )


def _provider_for_tier(tier: RouteTier, settings: Settings) -> ProviderConfig:
    # 经 provider_store 取生效配置（.env 默认 overlay 前端保存的覆盖）。
    from app.core.llm import provider_store

    return provider_store.resolve(tier.value, settings)


def assert_compliant_for_sensitive(
    sensitivity: Sensitivity, provider: ProviderConfig, settings: Settings | None = None
) -> None:
    """守护闸：涉密/海外敏感合同的 provider 必须是合规端点，否则阻断（红线2 新语义）。"""
    if sensitivity not in COMPLIANT_ONLY:
        return
    settings = settings or get_settings()
    compliant = _provider_for_tier(RouteTier(settings.compliant_tier), settings)
    # 合规判定：与 compliant_tier 档的 base_url+model 一致（即同一个 DeepSeek 端点）。
    if provider.base_url != compliant.base_url or provider.model != compliant.model:
        raise RoutingViolation(
            f"红线2 违反：{sensitivity.value} 合同只可走合规端点 "
            f"'{settings.compliant_tier}'（{compliant.name}），实际命中 '{provider.name}'"
        )


# 兼容旧引用名（agent backend / 守护测试）。
def assert_not_external_for_sensitive(
    sensitivity: Sensitivity, provider: ProviderConfig
) -> None:
    assert_compliant_for_sensitive(sensitivity, provider)


def maybe_redact(
    sensitivity: Sensitivity, text: str, settings: Settings | None = None, *,
    hard: bool | None = None, provider: ProviderConfig | None = None,
    known_entities=(), keep_kinds=(),
) -> tuple[str, dict[str, str], list[str], str]:
    """红线2 脱敏外送助手：喂外部 LLM 前按档位脱敏。

    返回四元组 ``(外送文本, mapping, redacted_kinds, ref_id)``。不脱敏时原样返回
    （空 mapping/kinds/ref_id）。mapping 只留服务端还原用，绝不外发；ref_id 是 mapping
    短指纹，用于审计关联（见 ``redactor.persist_mapping``）。

    档位逻辑（``hard`` 显式传入时优先，否则自动判定）：
    - ``hard=True`` → profile="all_external"（硬脱敏档：五类+手机/电话/邮箱/全角金额）。
    - ``hard=None``（默认）且给了 provider 且 ``provider.is_external and provider.enabled``
      → 自动 hard（外发启用的外部端点一律全类脱敏，"硬加密算法"档）。
    - 否则按旧规则：路由 ``requires_redaction=True``（含商业秘密+允许脱敏走国产）→ profile="base"。

    ``known_entities``：调用方已抽取的主体名等，先做精确替换再走通用正则（见 redactor._redact_known）。
    ``keep_kinds``：本次不脱敏的类别（仅要素抽取这类"输出就是该类值"的调用使用）。
    **调用点不要直接用本函数拼 prompt**，统一走 ``core.llm.outbound.prepare_outbound``（含截断预算与上下文块）。

    红线2 不变：COMPLIANT_ONLY（涉密/海外敏感）走合规端点不脱敏（requires_redaction=False），
    本函数**不改变路由决策**，只在确有外发可能时减少可定位标识。
    """
    decision = route(sensitivity, settings)
    if hard is None and provider is not None:
        hard = bool(getattr(provider, "is_external", False) and getattr(provider, "enabled", False))
    if hard:
        from app.core.llm.redactor import redact

        r = redact(text, profile="all_external", known_entities=known_entities, keep_kinds=keep_kinds)
        return r.text, r.mapping, r.redacted_kinds, r.ref_id
    if not decision.requires_redaction:
        return text, {}, [], ""
    from app.core.llm.redactor import redact

    r = redact(text, profile="base", known_entities=known_entities, keep_kinds=keep_kinds)
    return r.text, r.mapping, r.redacted_kinds, r.ref_id


def select_provider(
    sensitivity: Sensitivity, settings: Settings | None = None
) -> tuple[RouteDecision, ProviderConfig]:
    """决策 + 取 provider + 守护校验。所有调用点应经此函数取 provider。

    停用降级（前端可在设置停用某档）：首选档 `enabled=False` 时——
    - **一般国内**：沿 domestic→frontier→local 找第一个启用档（都合规）；全停用则报错。
    - **涉密/海外敏感/含商业秘密**：**不降级**（红线2：敏感只走合规端点档），首选档停用即报错请启用。
    """
    settings = settings or get_settings()
    decision = route(sensitivity, settings)
    provider = _provider_for_tier(decision.tier, settings)

    if not provider.enabled:
        if sensitivity == Sensitivity.GENERAL:
            for tier in (RouteTier.DOMESTIC, RouteTier.FRONTIER, RouteTier.LOCAL):
                alt = _provider_for_tier(tier, settings)
                if alt.enabled:
                    decision = RouteDecision(
                        sensitivity, tier,
                        requires_redaction=decision.requires_redaction,
                        allow_external=alt.is_external,
                        reason=f"{decision.reason}；首选档 {decision.tier.value} 已停用，降级到 {tier.value}",
                    )
                    provider = alt
                    break
            else:
                raise RoutingViolation("一般国内：所有 provider 档均已停用，请在设置启用至少一档。")
        else:
            raise RoutingViolation(
                f"{sensitivity.value}：路由档（{decision.tier.value}）已停用；"
                f"敏感合同不可降级到其他档（红线2），请在设置中启用该档。")

    assert_compliant_for_sensitive(sensitivity, provider, settings)
    return decision, provider
