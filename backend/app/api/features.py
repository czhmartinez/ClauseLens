"""功能可见性开关（管理员三档可配）：全员 / 仅内部岗 / 关闭。

定位：只控制**业务功能入口 + 对应接口**，与其他运行时开关共用 ``app_setting`` 表
（``core/app_settings.OVERRIDABLE``，保存即生效、跨副本在下一个请求跟上）；环境变量仍是默认值。

三档：
- ``all``   全员可用（默认，保持既有行为）；
- ``staff`` 仅内部管理岗（管理员/法务/财务）可用；
- ``off``   关闭——**含管理员**；管理员在「系统设置 · 功能可见性」可随时开回来。

边界（`tests/test_features.py` 守护）：
- 本模块只读 ``feature_*`` 键，**不参与**脱敏/分级路由/grounding/确定性判定/审计任何一条链路；
  关闭功能不改变审查结论、不删除已产生数据，只挡入口与接口。
- 白名单之外的 key 在导入期直接抛错（拼写错误暴露在启动期，不静默放行）。
"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, status

from app.config import get_settings
from app.core.roles import Role
from app.deps import CurrentUser, get_current_user

router = APIRouter(prefix="/features", tags=["features"])

# 功能注册表（后端口径）。前端 `lib/features.ts` 有同名注册表负责入口渲染，两处须同步。
FEATURE_KEYS: dict[str, dict[str, str]] = {
    "feature_draft": {"label": "合同起草", "desc": "模板/底稿 + 修订意见 → 修订版合同"},
    "feature_compare": {"label": "合同比对", "desc": "两版合同条款级差异对照"},
    "feature_key_info": {"label": "关键信息", "desc": "审批关键信息提炼与填报文本复制"},
    "feature_revision": {"label": "修改建议", "desc": "按审查结果生成修改建议稿/红线"},
    "feature_copilot": {"label": "AI 副驾", "desc": "划选即问的合同问答助手"},
    "feature_attachments": {"label": "附件核对", "desc": "定标单、合同评审表、结算单和价格清单与合同逐项核对"},
}

FEATURE_STATES: tuple[str, ...] = ("all", "staff", "off")

# 「仅内部岗」可用的角色：与首页驾驶舱的决策层口径一致。
STAFF_ROLES: frozenset[str] = frozenset({Role.ADMIN.value, Role.LEGAL.value, Role.FINANCE.value})


def _normalize(state: object) -> str:
    """非法值按 ``all`` 处理——配置坏掉不该把功能锁死（宁开放勿误关）。"""
    s = str(state or "").strip()
    return s if s in FEATURE_STATES else "all"


def feature_state(key: str) -> str:
    if key not in FEATURE_KEYS:
        raise KeyError(f"未注册的功能开关：{key}")
    return _normalize(getattr(get_settings(), key, "all"))


def feature_allows(key: str, user: CurrentUser) -> bool:
    state = feature_state(key)
    if state == "off":
        return False
    if state == "staff":
        return user.role in STAFF_ROLES
    return True


def _deny(key: str) -> HTTPException:
    label = FEATURE_KEYS[key]["label"]
    if feature_state(key) == "off":
        detail = f"该功能已由管理员关闭（{label}）。如需使用请联系系统管理员在「系统设置」中开启。"
    else:
        detail = f"该功能仅对内部管理岗（管理员/法务/财务）开放：{label}"
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def require_feature(key: str):
    """路由级依赖：按开关状态拦截接口（前端隐藏入口之外的第二道，防直连 URL / 直调 API）。"""
    if key not in FEATURE_KEYS:  # 导入期暴露拼写错误
        raise KeyError(f"未注册的功能开关：{key}")

    def _dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not feature_allows(key, user):
            raise _deny(key)
        return user

    return _dep


@router.get("")
@traced
def list_features(_: CurrentUser = Depends(get_current_user)) -> dict:
    """登录即可读：前端渲染入口用（只回开关状态，不含任何配置细节）。"""
    return {"features": {key: feature_state(key) for key in FEATURE_KEYS}}
