"""多智能体对抗复核（SPEC-19，默认关）：挑战者逐条质疑常法发现 + 漏报猎人补漏 + 代码仲裁。

定位：**结构化对抗管线，不是自由辩论**。学术证据（SPEC-19 §①）表明自由多智能体辩论会
推翻正确答案、放大误报；本模块因此把裁决权交给纯代码仲裁器 + 高危分歧升级人裁，
LLM 只承担「质疑」与「补漏」两个原管线没有的判断职责。

四条红线映射：
- 红线1：只标注常法 LegalRisk；确定性执行器/内规判定零接触；仲裁器是纯代码。
- 红线2：chat 走注入/分级路由同一路径（select_provider）；外发前 maybe_redact 脱敏、
  输出 restore 还原；挑战者/猎人**不带任何联网工具**。
- 红线3：挑战者只许依据合同原文与已引用法条反驳（prompt 硬约束）；猎人新发现的
  legal_basis **永远由代码检索派生**（同 reviewer._derive_hit 路径），LLM 写的依据不读。
- 红线4：猎人 prompt 排除内规七维度 + 服务侧关键词过滤双保险。

仲裁规则（纯代码）：
  refuted/downgraded + 原高危 → disputed「有争议·待法务裁决」（不降级不隐藏，召回保护）
  refuted + 中/低            → refuted「对抗驳回」（UI 折叠但保留可查，不删除）
  downgraded + 中/低         → downgraded（level 降级，adv_reason 记原级别）
  confirmed                  → confirmed
  挑战者失败/非法 JSON        → 该条保持原样（degraded 计数），不冤枉任何发现

chat 注入约定：与 reviewer 一致——chat=None 时 select_provider(sensitivity) 直连；
对抗复核**刻意不走 agent 编排**（无工具需求，Runner 纯增延迟，同 agent_internal=False 的论证）。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
import logging
import re
import time
from concurrent.futures import as_completed
from app.request_tracing import TraceThreadPoolExecutor as ThreadPoolExecutor

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.audit_log import write_audit
from app.config import Settings, get_settings
from app.core.legal.constants import INTERNAL_DIMS
from app.core.legal.law_router import select_laws_for_ctype
from app.core.legal.reviewer import _category, detect_foreign_law
from app.core.llm import provider_store
from app.core.llm.router import COMPLIANT_ONLY, Sensitivity, maybe_redact, route, select_provider
from app.db import release_conn
from app.core.parsing.models import ExtractedFacts
from app.models import Contract, LegalRisk, ReviewRecord

_log = logging.getLogger(__name__)

_LEVELS = {"高": 3, "中": 2, "低": 1}
_HUNTER_CAP = 3          # 猎人新发现上限（防补漏膨胀）
_CTX_WINDOW = 500        # 挑战者条款上下文窗口（定位点前后各 500 字）
_CTX_FALLBACK = 1500     # 定位失败时送的上下文长度

# 猎人发现的内规维度代码过滤词（红线4）。刻意不含「争议解决」——管辖合法性属常法维度，
# 内规只管「争议解决条款有利性」；过滤掉合法管辖发现会是误杀（prompt 层仍排除内规七维度）。
_INTERNAL_KEYWORDS = ("价税", "发票", "主体信息", "付款节点", "随货", "HSE", "廉政")

CHALLENGER_SYS = (
    "你是合同审查的「对抗挑战者」——职责是质疑另一条 AI 的常法审查结论，帮法务过滤误报。\n"
    "只许依据【合同原文上下文】与【该结论已引用的法条依据】反驳；不得引用未提供的法条，"
    "不得臆造合同内容（grounding 红线）。\n"
    "裁决三选一：\n"
    "- confirmed：结论成立（条款确实有此风险，依据适用）\n"
    "- downgraded：风险真实存在但级别偏高（给 suggested_level 与理由）\n"
    "- refuted：误报（条款被误读/断章取义/依据不适用/风险已被上下文其他条款覆盖）\n"
    "宁可放过可疑结论也不许编造反驳理由；拿不准 → confirmed 并在 reason 注明存疑。\n"
    '只返回 JSON：{"verdict":"confirmed|downgraded|refuted","reason":"≤120字",'
    '"suggested_level":"高|中|低 或 null"}'
)

HUNTER_SYS = (
    "你是合同审查的「漏报猎人」——另一 AI 已完成常法审查，你的职责是找出它【遗漏的高/中危法定风险】。\n"
    "聚焦：合同效力、强制性规定、显失公平/可撤销、违约金合理性、格式条款效力、知识产权归属、"
    "适用法律与管辖合法性、整体可执行性。\n"
    f"严禁重复内规已覆盖维度（由内规层负责）：{'、'.join(INTERNAL_DIMS)}。\n"
    "严禁重复下方「已发现风险」；低危/不确定不报；没有遗漏就如实返回空列表。\n"
    "不要输出 legal_basis 字段（法条依据由系统检索派生，你写的会被忽略）。\n"
    "problematic_text 必须从合同原文逐字摘录（不超过200字），不得改写；实在定位不到才给 null。\n"
    '只返回 JSON：{"missed":[{"level":"高|中","category":"liability|termination|payment|ip|'
    'governing_law|other","clause_ref","problematic_text","issue","suggestion"}]}'
)


def _loads_json(raw: str) -> dict:
    """跨 provider 稳健解析：剥代码围栏 + 截取首个 { 到末个 }（与 extractor 同思路）。"""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


class _AdvInvoker:
    """对抗复核的 LLM 调用封装：chat 注入优先，其次异构档，否则直连分级路由（红线2）；json_mode 失败降级重试。

    异构档（SPEC-19 v2）：挑战者/猎人与主审不同源，避免同源模型集体盲从。
    调用顺序 = chat（测试/注入）→ 异构档 LLMClient → select_provider 主审路由（同构回退）。
    """

    def __init__(self, chat, sensitivity: Sensitivity, hetero=None) -> None:
        self._chat = chat
        self.sensitivity = sensitivity
        self._hetero = hetero

    def __call__(self, messages: list[dict]) -> str:
        if self._chat is not None:
            return self._chat(messages, self.sensitivity)
        if self._hetero is not None:
            client = provider_store.client_for(self._hetero)
            try:
                return client.chat(messages, json_mode=True)
            except Exception:  # noqa: BLE001 - json_mode 对本地模型 400 不兼容 → 降级重试
                return client.chat(messages)
        _, provider = select_provider(self.sensitivity)
        client = provider_store.client_for(provider)
        try:
            return client.chat(messages, json_mode=True)
        except Exception:  # noqa: BLE001 - json_mode 对本地模型 400 不兼容 → 降级重试（extractor 先例）
            return client.chat(messages)


def _resolve_hetero(sensitivity: Sensitivity, settings: Settings):
    """解析对抗复核异构端点。返回 (provider|None, note|None)；None → 同构回退主审路由。

    红线2：涉密/海外敏感（COMPLIANT_ONLY）+ 异构档为外部端点 → 不使用异构，
    回退合规端点并显式注明（本轮同构）；is_external=False（本地/另一合规国产）→ 涉密亦可用。
    """
    p = provider_store.resolve("adversarial", settings)
    if not p.enabled or not p.base_url.strip() or not p.model.strip():
        return None, None
    if sensitivity in COMPLIANT_ONLY and p.is_external:
        return None, (f"异构端点「{p.name}」为外部端点，{sensitivity.value}合同按红线2回退合规端点"
                      "（本轮同构对抗）；如需涉密异构，请把异构档设为 is_external=False 的合规端点")
    return p, None


def _mask_fn(redact_map: dict[str, str]):
    """按 mapping 反向（原文→占位符）脱敏任意字段，与 full_text 的脱敏口径一致。"""
    pairs = sorted(((orig, ph) for ph, orig in redact_map.items()), key=lambda p: -len(p[0]))

    def _mask(text: str | None) -> str:
        out = text or ""
        for orig, ph in pairs:
            if orig:
                out = out.replace(orig, ph)
        return out

    return _mask


def _context_window(send_text: str, masked_anchor: str | None) -> str:
    """取风险条款上下文：problematic_text 定位点 ±_CTX_WINDOW；定位失败回退文首。"""
    if masked_anchor:
        idx = send_text.find(masked_anchor)
        if idx != -1:
            return send_text[max(0, idx - _CTX_WINDOW) : idx + len(masked_anchor) + _CTX_WINDOW]
    return send_text[:_CTX_FALLBACK]


def _challenge_one(invoker: _AdvInvoker, mask, send_text: str, risk: LegalRisk) -> tuple[int, dict | None]:
    """对单条风险跑挑战者。返回 (risk_row_id, verdict_dict)；失败/非法 JSON → (id, None)。"""
    payload = {
        "level": risk.level, "clause_ref": risk.clause_ref, "issue": mask(risk.issue),
        "problematic_text": mask(risk.problematic_text), "legal_basis": mask(risk.legal_basis),
        "suggestion": mask(risk.suggestion),
    }
    ctx = _context_window(send_text, mask(risk.problematic_text))
    messages = [
        {"role": "system", "content": CHALLENGER_SYS},
        {"role": "user", "content": f"合同原文上下文：\n{ctx}\n\n待质疑的审查结论：\n"
                                   f"{json.dumps(payload, ensure_ascii=False)}"},
    ]
    try:
        data = _loads_json(invoker(messages))
        verdict = str(data.get("verdict") or "").strip()
        if verdict not in ("confirmed", "downgraded", "refuted"):
            return risk.id, None
        reason = str(data.get("reason") or "").strip()[:500]
        level = str(data.get("suggested_level") or "").strip()
        return risk.id, {"verdict": verdict, "reason": reason,
                         "suggested_level": level if level in _LEVELS else None}
    except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整批（降级计数，发现保持原样）
        _log.warning("对抗挑战者失败（risk_id=%s，该条保持原样）: %s", risk.id, exc)
        return risk.id, None


def _hunt(invoker: _AdvInvoker, send_text: str, known_issues: list[str]) -> list[dict]:
    """漏报猎人：找已审查遗漏的高/中危法定风险。失败 → []（不阻断）。"""
    known = "；".join(known_issues) or "（无）"
    messages = [
        {"role": "system", "content": HUNTER_SYS},
        {"role": "user", "content": f"已发现风险（勿重复）：\n{known}\n\n合同全文：\n{send_text[:6000]}"},
    ]
    try:
        data = _loads_json(invoker(messages))
    except Exception as exc:  # noqa: BLE001
        _log.warning("漏报猎人失败（按零补漏处理）: %s", exc)
        return []
    out = []
    for m in data.get("missed") or []:
        if isinstance(m, dict):
            out.append(m)
    return out[:_HUNTER_CAP]


def _is_internal_dim(text: str) -> bool:
    return any(k in text for k in _INTERNAL_KEYWORDS)


def _derive_basis(retriever, issue: str, law_names: list[str] | None):
    """猎人发现的法条依据：代码检索派生（红线3，LLM 写的依据不读）。无命中 → None（ungrounded）。"""
    if retriever is None or not issue.strip():
        return None
    try:
        hits = retriever.search(issue, 1, law_names=law_names)
    except TypeError:  # 兼容老 retriever 接口（无 law_names 形参）
        try:
            hits = retriever.search(issue, 1)
        except Exception:  # noqa: BLE001
            return None
    except Exception:  # noqa: BLE001 - 派生检索失败不阻断，按 ungrounded 处理
        return None
    return hits[0] if hits else None


@traced
def run_adversarial_review(db: Session, review_id: int, *, chat=None, retriever=None,
                           settings: Settings | None = None, user=None,
                           still_held=None) -> dict:
    """对一条已完成常法步的审查记录跑对抗复核（幂等：重跑覆盖旧裁决、清旧猎人发现）。

    返回 {"legal": {"overall_risk", "risks": [...]}, "adv": 汇总, "duration_ms"}。
    违反前置（无外法域实质意见原则/未跑常法）抛 ValueError，由 API 层映射 409。
    """
    settings = settings or get_settings()
    t0 = time.perf_counter()
    rec = db.get(ReviewRecord, review_id)
    if rec is None:
        raise ValueError("审查记录不存在")
    if rec.grounding_mode is None:
        raise ValueError("该审查尚未跑常法步，无法对抗复核")
    contract = db.get(Contract, rec.contract_id)
    # 与主审同口径：优先 cleaned_text（内容解析的文本修复产物），否则原文——保证挑战者核对
    # 的文本与主审视证据的文本一致（修复点解析预览可核对；未应用修复=原文零变化）。
    if contract is not None:
        _facts = ExtractedFacts.model_validate(contract.extracted_facts or {})
        full_text = getattr(_facts, "cleaned_text", None) or contract.full_text or ""
    else:
        full_text = ""
    if detect_foreign_law(full_text):
        raise ValueError("外法域合同常法层不出实质意见，对抗复核不适用")
    try:
        sensitivity = Sensitivity(contract.sensitivity) if contract else Sensitivity.GENERAL
    except ValueError:
        sensitivity = Sensitivity.GENERAL

    # 幂等：清掉上一轮对抗痕迹（删猎人补插行 + 清原行 adv_*），再重新裁决。
    rows = db.execute(
        select(LegalRisk).where(LegalRisk.review_id == review_id).order_by(LegalRisk.id)
    ).scalars().all()
    for r in rows:
        if r.adv_origin == "hunter":
            db.delete(r)
        else:
            r.adv_verdict = None
            r.adv_reason = None
            r.adv_origin = None
    db.flush()
    rows = [r for r in rows if r.adv_origin != "hunter"]
    # 清完旧裁决就提交并放开连接：下面挑战者+猎人是实测 130 秒级的并发 LLM，事务开着必被
    # 服务端 90 秒掐断（见 db.release_conn），那才是"对抗复核在生产一定失败"的原因。
    # 代价：这一步之后跑失败的话，旧裁决已经清掉了 —— 本功能是显式触发且幂等，重跑即可。
    release_conn(db)

    # 异构端点解析（SPEC-19 v2）：配置且允许 → 挑战者/猎人走异构（与主审不同源，避免同源盲从）；
    # 未配置/被红线2 拦下 → 同构回退主审路由（note 明示）。
    hetero, hetero_note = _resolve_hetero(sensitivity, settings)

    # 红线2 脱敏外送（镜像 reviewer）：按**实际使用的** provider 判定脱敏档位——外部异构端点
    # 自动触发 all_external 硬脱敏；风险字段按 mapping 反向脱敏（与 full_text 同口径），
    # LLM 输出再 restore 还原。
    provider = hetero
    if provider is None and chat is None and sensitivity not in COMPLIANT_ONLY:
        try:
            _, provider = select_provider(sensitivity)
        except Exception:  # noqa: BLE001 - 取 provider 失败不阻断（invoker 会再取并报错）
            provider = None
    send_text, redact_map, _kinds, _ref = maybe_redact(sensitivity, full_text, provider=provider)
    mask = _mask_fn(redact_map)
    from app.core.llm.redactor import restore as _restore

    invoker = _AdvInvoker(chat, sensitivity, hetero=hetero)

    # 挑战者按高>中>低优先、封顶 max_findings（封顶成本/延迟）；猎人与挑战者同池并发。
    max_findings = max(1, int(getattr(settings, "adversarial_max_findings", 8) or 8))
    targets = sorted(rows, key=lambda r: (-_LEVELS.get(r.level, 0), r.id))[:max_findings]
    known_issues = [mask(r.issue or r.clause_ref or "") for r in rows]
    verdicts: dict[int, dict | None] = {}
    missed_raw: list[dict] = []
    workers = max(1, int(getattr(settings, "rule_concurrency", 8) or 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        challenge, hunt = provider_store.scoped(_challenge_one), provider_store.scoped(_hunt)
        futures = {pool.submit(challenge, invoker, mask, send_text, r): ("challenge", r.id)
                   for r in targets}
        futures[pool.submit(hunt, invoker, send_text, known_issues)] = ("hunt", None)
        for fut in as_completed(futures):
            kind, _ = futures[fut]
            if kind == "hunt":
                missed_raw = fut.result()
            else:
                rid, verdict = fut.result()
                verdicts[rid] = verdict

    # 代码仲裁（不用 LLM 投票——SPEC-19 §①：自由辩论会推翻正确答案/放大误报）。
    pre_levels = [r.level for r in rows]   # 仲裁前级别：overall 按原结论算（对抗不改写原结论，保守）
    n_confirmed = n_downgraded = n_refuted = n_disputed = 0
    degraded = sum(1 for r in targets if verdicts.get(r.id) is None)
    for r in targets:
        v = verdicts.get(r.id)
        if v is None:
            continue
        verdict, reason, suggested = v["verdict"], v["reason"], v["suggested_level"]
        if r.level == "高" and verdict in ("refuted", "downgraded"):
            # 高危被质疑一律升级人裁，绝不自动降级/驳回（召回保护）
            r.adv_verdict = "disputed"
            note = "主张误报" if verdict == "refuted" else f"建议降为{suggested or '低'}"
            r.adv_reason = f"挑战者{note}，但原定为高危——按保守原则不作数，待法务裁决：{reason}"
            n_disputed += 1
        elif verdict == "refuted":
            r.adv_verdict = "refuted"
            r.adv_reason = reason
            n_refuted += 1
        elif verdict == "downgraded" and suggested and _LEVELS[suggested] < _LEVELS.get(r.level, 0):
            r.adv_reason = f"原级别 {r.level}；{reason}"
            r.level = suggested
            r.adv_verdict = "downgraded"
            n_downgraded += 1
        else:
            r.adv_verdict = "confirmed"
            r.adv_reason = reason
            n_confirmed += 1

    # 猎人新发现：内规维度过滤（红线4）+ 与已知发现去重 + 法条依据代码派生（红线3）。
    law_names = select_laws_for_ctype(contract.ctype if contract else None)
    hunter_added = 0
    existing_blob = [(r.issue or "") + (r.problematic_text or "") for r in rows]
    for m in missed_raw:
        issue = _restore(str(m.get("issue") or "").strip(), redact_map)
        ptext = _restore(str(m.get("problematic_text") or "").strip(), redact_map)
        if not issue:
            continue
        if _is_internal_dim(issue + ptext):
            continue
        # 去重：问题描述或摘录与既有发现互相包含 → 视为重复，跳过
        if any((issue and issue in blob) or (ptext and ptext in blob) for blob in existing_blob):
            continue
        level = str(m.get("level") or "中").strip()
        if level not in _LEVELS:
            level = "中"
        hit = _derive_basis(retriever, issue, law_names)
        row = LegalRisk(
            review_id=review_id, level=level, category=_category(m.get("category")),
            clause_ref=_restore(str(m.get("clause_ref") or "").strip(), redact_map) or None,
            problematic_text=ptext or None, issue=issue,
            legal_basis=(hit.law_name + (f" {hit.article_no}" if hit.article_no else "")
                         + f"：{hit.text}") if hit else None,
            basis_chunk_id=hit.chunk_id if hit else None,
            basis_source=getattr(hit, "source", None) if hit else None,
            suggestion=_restore(str(m.get("suggestion") or "").strip(), redact_map) or None,
            confidence=None, adv_origin="hunter", adv_verdict=None,
            adv_reason="漏报猎人补漏发现（对抗复核），法条依据由检索派生，须法务复核",
        )
        db.add(row)
        existing_blob.append(issue + ptext)
        hunter_added += 1

    duration_ms = int((time.perf_counter() - t0) * 1000)
    summary = {
        "challenged": len(targets), "confirmed": n_confirmed, "downgraded": n_downgraded,
        "refuted": n_refuted, "disputed": n_disputed, "hunter_added": hunter_added,
        "degraded": degraded, "unchallenged": max(0, len(rows) - len(targets)),
        # 异构执行标识（SPEC-19 v2）：hetero=False=同构回退（未配置异构档或被红线2 拦下）
        "hetero": hetero is not None,
        "hetero_model": f"{hetero.name}/{hetero.model}" if hetero else None,
        "note": hetero_note,
        "duration_ms": duration_ms,
    }
    if still_held is not None and not still_held():
        db.rollback()
        from app.core.contract_lock import LockLost
        raise LockLost(rec.contract_id)
    db.commit()
    write_audit(db, kind="review", action="adversarial_review", user_id=user,
                contract_id=rec.contract_id, verdict=summary,
                basis={"review_id": review_id, "hetero": hetero is not None,
                       "hetero_model": summary["hetero_model"]},
                route=route(sensitivity).tier.value)

    final_rows = db.execute(
        select(LegalRisk).where(LegalRisk.review_id == review_id).order_by(LegalRisk.id)
    ).scalars().all()
    overall = max(pre_levels, key=lambda lv: _LEVELS.get(lv, 0)) if pre_levels else "低"
    return {
        "legal": {"overall_risk": overall,
                  "risks": [_risk_dict(r) for r in final_rows]},
        "adv": summary, "duration_ms": duration_ms,
    }


def _risk_dict(x: LegalRisk) -> dict:
    """LegalRisk 行的序列化（与 get_review 冷加载同构，含对抗复核三字段）。"""
    return {"level": x.level, "category": x.category or "other", "clause_ref": x.clause_ref,
            "problematic_text": x.problematic_text, "issue": x.issue, "legal_basis": x.legal_basis,
            "basis_chunk_id": x.basis_chunk_id, "basis_source": x.basis_source,
            "web_citations": x.web_citations or [], "suggestion": x.suggestion,
            "revised_text": x.revised_text, "confidence": x.confidence,
            "adv_verdict": x.adv_verdict, "adv_reason": x.adv_reason, "adv_origin": x.adv_origin}
