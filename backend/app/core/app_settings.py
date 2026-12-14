"""全局运行时开关的界面覆盖层（``app_setting`` 表）。环境变量仍是默认值。

为什么又回来了
~~~~~~~~~~~~~~
2026-09-02 后端去状态化时把整层热改删了（0016 建 app_kv、0017 当天 drop），理由是「落盘
要挂 PVC、backend 有状态」+「生产从没用过」。0019 已经为 provider 三档推翻过这两条：不落盘、
走 PG，第一条不成立；接了 AI 网关之后模型和 team 白名单随时变，第二条也失效。运行时开关
是同一件事 —— 法宝刚接上、agent 编排开关本身就是为了对比效果做的，每试一次都要改 deploy 仓
加滚动重启，等于不试。

值怎么生效
~~~~~~~~~~
``config.get_settings()`` 在环境变量之上叠这一层（``_ACTIVE``）。这里刻意**不是**请求级
作用域：这些是**全局**开关（不像网关 key 那样按人不同），两个并发请求把同一份 DB 值写进
同一个 dict 是幂等的。

跨副本靠"每个认证请求刷一次"（``deps.get_current_user`` 调 ``refresh``）：谁改了，别的副本
在它的下一个请求就跟上，不需要轮询、不需要副本间通信。代价是一条按主键扫的小表查询。
DB 读不到（表还没建 / 抖动）时**沿用手上的值**，绝不把开关静默清回默认 —— 那会让"我明明
关了联网检索"变成"它又自己开了"。

**COMPLIANT_TIER 不在这里**：涉密/海外敏感发去哪一档是红线2 的信任锚，只认环境变量。
"""
from __future__ import annotations

import json
import logging

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

_log = logging.getLogger(__name__)

# 可在界面上改的键 → 类型。加键要问一句「它错了会不会破红线」：
# provider 的 is_external、COMPLIANT_TIER 这类"信任锚"永远不进这个名单。
OVERRIDABLE: dict[str, type] = {
    "agent_mode": str,               # off / openai_sdk / claude_sdk
    "agent_internal": bool,          # 内规判定走 agent 编排（默认关＝直连提速）
    "agent_legal": bool,             # 常法审查走 agent 编排（默认关＝直连提速）
    "law_search_enabled": bool,      # 联网查法条（仅一般国内，红线2 门控在代码里）
    "pkulaw_enabled": bool,          # 北大法宝（境内权威库，全档位可用，涉密硬脱敏）
    "case_search_enabled": bool,     # 判例检索（参考，非 grounding 依据）
    "ocr_enabled": bool,             # 图片 / 扫描件 OCR（本地推理）
    "adversarial_review": bool,      # 对抗复核（显式触发，默认关）
    "company_verify_enabled": bool,  # 主体真实性核验（顾问层）
    "multimodal_enabled": bool,      # 扫描件版式 VLM 理解（默认关）
    "text_repair_enabled": bool,     # 内容解析同轮修复 OCR/错别字（数字/日期待人工确认）
    "text_restructure_enabled": bool,  # 版式打散时 LLM 还原段落顺序（不改字，校验不过回退）
    "semantic_gate_enabled": bool,   # L2 语义闸：只升档提示，不自动改判
    "ner_enabled": bool,             # L1 本地 NER 补裸实体（只加强脱敏，不放松）
    "ner_model_download": bool,      # 允许首次用时下载 NER 模型（内网建议关）
    "group_entity_keywords": list,   # 集团主体名录关键字（判定我方买卖方向）
    # 功能可见性三档（all / staff / off）：只挡入口与接口，不碰任何红线链路（见 api/features.py）
    "feature_draft": str,
    "feature_compare": str,
    "feature_key_info": str,
    "feature_revision": str,
    "feature_copilot": str,
    "feature_attachments": str,
}

_AGENT_MODES = ("off", "openai_sdk", "claude_sdk")
_FEATURE_STATES = ("all", "staff", "off")
_VALUE_MAX = 256  # app_setting.value 列宽

_ACTIVE: dict[str, object] = {}


class InvalidSetting(ValueError):
    """值不合法（未知键 / 枚举外的取值）。调用方转成 400，别让它变 500。"""


class VersionConflict(ValueError):
    """某个开关在当前管理员加载页面后已被其他管理员修改。"""


def _decode(key: str, raw: str) -> object:
    """库里的字符串 → 声明的类型。解不出来就当没覆盖（不猜、不抛）。"""
    typ = OVERRIDABLE.get(key)
    if typ is bool:
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if typ is str:
        return str(raw)
    if typ is list:
        try:
            v = json.loads(raw)
        except ValueError:
            return None
        return [str(x) for x in v] if isinstance(v, list) else None
    return None


def encode(key: str, value: object) -> str:
    """写库前的规范化 + 校验。**枚举必须在这里挡住**：agent_mode 写成别的字符串会让
    ``get_agent_backend`` 在下一次审查时直接抛（它刻意不静默降级），等于把系统点坏。"""
    if key not in OVERRIDABLE:
        raise InvalidSetting(f"未知开关：{key}")
    if OVERRIDABLE[key] is bool:
        return "true" if bool(value) else "false"
    if OVERRIDABLE[key] is list:
        if not isinstance(value, (list, tuple)):
            raise InvalidSetting(f"{key} 须为字符串列表")
        items = [str(x).strip() for x in value if str(x).strip()]
        raw = json.dumps(items, ensure_ascii=False)
        if len(raw) > _VALUE_MAX:
            raise InvalidSetting(f"{key} 内容过长（上限 {_VALUE_MAX} 字符）")
        return raw
    if key == "agent_mode":
        v = str(value)
        if v not in _AGENT_MODES:
            raise InvalidSetting(f"agent_mode 只能是 {'/'.join(_AGENT_MODES)}，收到 {v!r}")
        return v
    if key.startswith("feature_"):
        v = str(value)
        if v not in _FEATURE_STATES:
            raise InvalidSetting(f"{key} 只能是 {'/'.join(_FEATURE_STATES)}，收到 {v!r}")
        return v
    return str(value)


def active() -> dict[str, object]:
    """当前生效的覆盖（只含真被改过的键）。"""
    return dict(_ACTIVE)


def refresh(db: Session) -> None:
    """从库里重读覆盖并让 ``get_settings()`` 的派生值失效。"""
    from app.models import AppSetting

    try:
        rows = db.execute(select(AppSetting)).scalars().all()
    except Exception as exc:  # noqa: BLE001 - 表还没建（alembic 之前）/ DB 抖动
        _log.debug("读运行时开关失败，沿用当前值：%s", exc)
        return
    fresh = {}
    for r in rows:
        v = _decode(r.key, r.value)
        if v is not None:
            fresh[r.key] = v
    if fresh != _ACTIVE:
        _ACTIVE.clear()
        _ACTIVE.update(fresh)
        from app.config import invalidate_overlay

        invalidate_overlay()


def save(db: Session, fields: dict, *, expected_versions: dict[str, int], user: str | None = None) -> dict[str, object]:
    """写入覆盖并立刻生效。返回真正落库的那些键值。

    ``None`` 表示"这一项不改"；要回到环境变量的值，把它显式设成环境变量那个值即可
    （这一层的语义是"当前生效值"，不做三态，界面上也就没有"清空"这个含糊的按钮）。
    """
    from app.models import AppSetting

    prepared: dict[str, tuple[str, object, int]] = {}
    for key, value in fields.items():
        if value is None:
            continue
        raw = encode(key, value)          # 不合法直接抛，一个都不落
        if key not in expected_versions:
            raise VersionConflict(f"开关 {key} 缺少版本号，请刷新后重试")
        prepared[key] = (raw, _decode(key, raw), int(expected_versions[key]))

    written: dict[str, object] = {}
    try:
        for key, (raw, decoded, expected) in prepared.items():
            row = db.get(AppSetting, key)
            if row is None:
                if expected != 0:
                    raise VersionConflict(f"开关 {key} 已被他人更新，请刷新后重试")
                db.add(AppSetting(key=key, value=raw, version=1, updated_by=user))
            else:
                changed = db.execute(
                    update(AppSetting)
                    .where(AppSetting.key == key, AppSetting.version == expected)
                    .values(value=raw, version=expected + 1, updated_by=user)
                )
                if changed.rowcount != 1:
                    raise VersionConflict(f"开关 {key} 已被他人更新，请刷新后重试")
            written[key] = decoded
        if written:
            db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise VersionConflict("开关已被他人更新，请刷新后重试") from exc
    except Exception:
        db.rollback()
        raise
    if written:
        refresh(db)
    return written
