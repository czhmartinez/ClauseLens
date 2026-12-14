"""verify_company —— 主体真实性核验工具（顾问层，不碰确定性执行器）。

与确定性「主体信息完整性」执行器分工：
- 执行器（`core/rules/executors/deterministic/entity.py`）：合同内字段齐全性（名称/信用代码/法人非空），
  纯代码判定，红线1，本工具**一行不动**。
- 本工具：按公司名/信用代码查**真实工商登记**（注册状态/法人/经营异常名录），判断"这家公司在
  工商系统里是否真实、是否仍存续、法人是否对得上、是否被列入异常"。属**顾问信息**——只展示给
  法务/业务参考，**绝不参与判定、绝不喂确定性执行器、绝不影响 gate**。

红线2：查询词只含**公司名/统一社会信用代码**（公开工商信息），不含合同正文/金额/条款；
正常经天眼查开放平台（境内）查询。涉密/海外敏感主体默认仍查（公开工商信息不构成泄密），
但可用 ``company_verify_sensitive_blocked`` 配置关掉（默认关=仍查）。

降级链（核验失败绝不阻断审查）：
未启用 → 未配置 token → 查询失败 → 查无结果，一律如实标注、返回 verified=False，不编造。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app.config import Settings, get_settings
from app.core.parsing.models import PartyInfo

_log = logging.getLogger(__name__)

# 天眼查开放平台（open.api.tianyancha.com）公开 API 形态；token 走 Authorization 头。
# 注：kimi-datasource MCP 的 tianyancha 数据源描述在本轮施工时不可达（fetch failed），
# 故按天眼查开放平台公开契约直连；MCP 恢复后可在本适配层内替换调用通道，对外契约不变。
_TYC_BASE = "http://open.api.tianyancha.com/services/open"
# 经营异常名录「列入」类型（天眼查 putIn/punish 字段值）
_ABNORMAL_PUTIN = ("列入经营异常名录", "列入严重违法失信名单")


@dataclass
class CompanyInfo:
    """单个主体的工商核验结果（顾问信息，不参与判定）。"""

    queried: bool = False                    # 是否真正发起了查询（未启用/未配 token → False）
    verified: bool = False                   # 登记状态正常，已提供的主体信息一致且查询完整
    company_name: str | None = None          # 工商登记的公司名（以工商为准）
    credit_code: str | None = None           # 工商登记的统一社会信用代码
    legal_person: str | None = None          # 工商登记的法定代表人
    registration_status: str | None = None   # 登记状态原文（存续/在业/注销/吊销/迁出…）
    abnormal_list: list[str] = field(default_factory=list)  # 经营异常名录（列入原因）
    warnings: list[str] = field(default_factory=list)       # 核验警示（状态异常/法人不一致/列入异常）
    note: str = ""                           # 状态说明（未启用/未配置/查询失败/查无结果）


@dataclass
class CompanyVerifyResult:
    """一份合同全部主体的核验汇总。"""

    enabled: bool = False                    # 功能开关是否打开
    parties: list[CompanyInfo] = field(default_factory=list)  # 与 facts.parties 对齐（按 role/name 标注）
    roles: list[str] = field(default_factory=list)            # parties[i] 对应主体角色（甲方/乙方…）
    note: str = ""


class CompanyVerifyProvider(Protocol):
    """按公司名/信用代码查工商登记 + 经营异常。返回 (基本信息 dict, 异常名录 list[str])。"""

    def lookup(self, *, name: str | None, credit_code: str | None) -> tuple[dict, list[str]]:
        ...


class NullCompanyVerify:
    """默认 provider：不查询、不编造。"""

    def lookup(self, *, name: str | None, credit_code: str | None) -> tuple[dict, list[str]]:
        return {}, []


class TianyanchaVerify:
    """天眼查开放平台适配：工商基本信息 + 经营异常名录。token 为空即视为未配置（抛错由入口降级）。"""

    def __init__(self, token: str, *, base: str = _TYC_BASE, timeout: float = 20.0) -> None:
        if not token:
            raise ValueError("天眼查 token 未配置")
        self._headers = {"Authorization": token}
        self._base = base.rstrip("/")
        self._timeout = timeout

    def _get(self, path: str, params: dict) -> dict:
        with httpx.Client(timeout=self._timeout) as cli:
            resp = cli.get(f"{self._base}{path}", params=params, headers=self._headers)
        resp.raise_for_status()
        data = resp.json()
        # 天眼查返回 {"error_code": 0, "reason": "ok", "result": ...}；非 0 抛错走降级
        if isinstance(data, dict) and data.get("error_code") not in (0, None):
            raise RuntimeError(f"天眼查 error_code={data.get('error_code')} {data.get('reason')}")
        return data.get("result") if isinstance(data, dict) else data

    def lookup(self, *, name: str | None, credit_code: str | None) -> tuple[dict, list[str]]:
        keyword = (credit_code or name or "").strip()
        if not keyword:
            return {}, []
        # 工商基本信息（按信用代码优先，其次公司名）
        basic = self._get("/ic/baseinfo/normalV2", {"keyword": keyword}) or {}
        info = basic if isinstance(basic, dict) else {}
        # 经营异常名录（按公司名查；credit_code 命中后工商名更准）
        abnormal: list[str] = []
        qname = (info.get("name") or name or "").strip()
        if qname:
            try:
                ab = self._get("/ic/abnormal/normalV2", {"keyword": qname}) or {}
                items = ab.get("items") if isinstance(ab, dict) else None
                for it in (items or []):
                    put_in = str(it.get("putIn") or it.get("putReason") or "")
                    if any(k in put_in for k in _ABNORMAL_PUTIN) or it.get("putReason"):
                        reason = str(it.get("putReason") or put_in or "列入经营异常名录").strip()
                        date = str(it.get("putDate") or "").strip()
                        abnormal.append(f"{reason}（{date}）" if date else reason)
            except Exception as exc:  # noqa: BLE001 - 异常名录查询失败不拖垮基本信息
                info["abnormal_query_failed"] = True
                _log.warning("天眼查经营异常查询失败 type=%s", type(exc).__name__)
        return info, abnormal


# ---- 归一化判定（纯代码，不依赖 LLM）----

# 登记状态算"正常存续"的关键词（在业/存续/正常/开业）；注销/吊销/迁出/清算为异常
_OK_STATUS = ("存续", "在业", "正常", "开业")
_BAD_STATUS = ("注销", "吊销", "迁出", "清算", "停业", "撤销")

# 统一社会信用代码（18 位，排除 IOSVZ）
_CREDIT_CODE_RE = re.compile(r"^[0-9A-HJ-NP-RTUWXY]{18}$")


def _norm(s: str | None) -> str:
    """仅消除空白和括号字形差异，保留完整主体名称。"""
    if not s:
        return ""
    t = re.sub(r"[\s　()（）]", "", s)
    return t.strip().lower()


def _status_ok(reg_status: str | None) -> bool | None:
    """登记状态是否正常：None=无法判断（查无状态）；True=存续；False=注销/吊销等异常。"""
    if not reg_status:
        return None
    s = str(reg_status)
    if any(k in s for k in _BAD_STATUS):
        return False
    if any(k in s for k in _OK_STATUS):
        return True
    return None  # 未识别状态词（如「迁出」边缘），不武断 → 交给 warnings 如实展示


def verify_party(party: PartyInfo, *, provider: CompanyVerifyProvider) -> CompanyInfo:
    """核验单个主体：查工商登记 → 比对合同字段（公司名/法人/信用代码）→ 汇总警示。纯代码比对。"""
    info, abnormal = provider.lookup(name=party.name, credit_code=party.tax_id)
    return evaluate_party(party, info, abnormal)


def evaluate_party(party: PartyInfo, info: dict, abnormal: list[str]) -> CompanyInfo:
    """比对真实查询结果；查询缺项和身份差异均不能标记为核验通过。"""
    out = CompanyInfo(queried=True, abnormal_list=abnormal)
    if not info:
        out.note = "工商系统未查到该主体（公司名/信用代码可能有误，或已注销）"
        out.warnings.append("未查到工商登记：请人工核对公司名称与统一社会信用代码")
        return out

    out.company_name = info.get("name")
    out.credit_code = info.get("creditCode") or info.get("credit_code")
    out.legal_person = info.get("legalPersonName") or info.get("legal_person")
    out.registration_status = info.get("regStatus") or info.get("registration_status")

    ok = _status_ok(out.registration_status)
    if ok is False:
        out.warnings.append(f"登记状态异常：{out.registration_status}（建议核实主体资格）")
    elif ok is None:
        out.warnings.append(f"登记状态为「{out.registration_status or '未返回'}」，请人工确认主体存续")
    if party.name and _norm(party.name) != _norm(out.company_name):
        out.warnings.append(f"公司名称不一致或未返回：合同「{party.name}」 vs 工商「{out.company_name or '未返回'}」")

    # 法人一致性（合同写了法人才比对；合同没写 → 只展示工商法人，不判不一致）
    if party.legal_rep and out.legal_person and _norm(party.legal_rep) != _norm(out.legal_person):
        out.warnings.append(f"法定代表人不一致：合同「{party.legal_rep}」 vs 工商「{out.legal_person}」")
    elif party.legal_rep and not out.legal_person:
        out.warnings.append("工商未返回法定代表人，合同法人信息尚未核实")
    # 信用代码一致性（合同写了信用代码且工商返回了，不一致要警示——可能是抽错或张冠李戴）
    if party.tax_id and party.tax_id.strip().upper() != (out.credit_code or "").strip().upper():
        out.warnings.append(f"信用代码不一致：合同「{party.tax_id}」 vs 工商「{out.credit_code or '未返回'}」")
    # 经营异常名录
    for ab in abnormal:
        out.warnings.append(f"经营异常名录：{ab}")
    if info.get("abnormal_query_failed"):
        out.warnings.append("经营异常名录查询失败，尚未核实异常记录")
    out.verified = ok is True and not out.warnings
    if not out.warnings:
        out.note = "工商登记核验通过（存续、合同已提供的主体字段一致、未见异常名录；不含行业资质）"
    return out


@traced
def verify_company(
    parties: list[PartyInfo],
    *,
    settings: Settings | None = None,
    provider: CompanyVerifyProvider | None = None,
) -> CompanyVerifyResult:
    """主体真实性核验入口（顾问层）。开关关 → 直接返回 disabled，零行为变化。"""
    settings = settings or get_settings()
    if not getattr(settings, "company_verify_enabled", False):
        return CompanyVerifyResult(enabled=False, note="主体真实性核验未启用（company_verify_enabled=False）")

    token = getattr(settings, "tianyancha_token", "") or ""
    if provider is None:
        if not token:
            return CompanyVerifyResult(enabled=True, note="已启用但天眼查 token 未配置（tianyancha_token 为空），未核验。")
        try:
            provider = TianyanchaVerify(token)
        except Exception as exc:  # noqa: BLE001
            return CompanyVerifyResult(enabled=True, note=f"核验服务初始化失败（{type(exc).__name__}），未核验。")

    result = CompanyVerifyResult(enabled=True)
    for p in parties or []:
        # 只对"看起来像公司"的主体核验（有公司名或有效信用代码）；个人/空主体跳过
        has_code = bool(p.tax_id and _CREDIT_CODE_RE.match(p.tax_id.strip()))
        if not p.name and not has_code:
            continue
        try:
            info = verify_party(p, provider=provider)
        except Exception as exc:  # noqa: BLE001 - 单主体核验失败不阻断其余主体与整体审查
            _log.warning("主体核验失败（%s）：%s", p.name or p.tax_id, exc)
            info = CompanyInfo(queried=True, note=f"核验失败（{type(exc).__name__}），请人工核实。")
        result.parties.append(info)
        result.roles.append(p.role or "主体")
    if not result.parties:
        result.note = "未识别到可核验的公司主体（无公司名/信用代码）"
    return result
