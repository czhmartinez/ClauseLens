"""Bounded Agent 审查编排（P3.1）：长合同拆解 → 分批 agent 审查 → 汇总裁决。

与 `as_chat`（单次 chat 粒度）的区别：本编排器把**长合同按条款切段**，每段作为一个
Bounded Agent 任务（可主动调 search_law 查法条 grounding），逐段识别常法风险后**汇总裁决**
（去重、按 severity 排序、整体定级）。

红线：
- 红线2：每段 agent 仍走 ``get_agent_backend().as_chat``，涉密/海外敏感由 ``AgentBackend.run``
  边界硬约束走本地端点；编排本身不改变路由（默认 off → NoneBackend 直跑，零行为变化）。
- 红线3：grounding 仍由 LegalReviewer 内部法条检索 + 不编造机制保障；本编排只负责"拆解+汇总"，
  不引入新的幻觉面（每段审查复用 LegalReviewer）。
- 红线4：常法仍排除内规维度（每段沿用 LEGAL_SYS 的排除指令）。

不依赖 agent_mode：``chat`` 为 None 时每段直连 reviewer（走分级路由），agent 只是 chat 的一种实现。

确定性骨架不变：内规/价税勾稽等确定性判定**不经过本编排**（仍由确定性执行器纯代码做，红线1）。
本编排只替代"常法单次大合同 LLM"这一条路径（长合同切片提质）。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging
import re
from dataclasses import dataclass, field

from app.config import Settings, get_settings
from app.core.legal.retriever import LawRetriever
from app.core.llm.router import Sensitivity
from app.core.parsing.clause_splitter import clause_no_level, split_clauses
from app.schemas.legal import LegalReviewResult, LegalRiskOut
from app.services.legal_review import review_legal

log = logging.getLogger(__name__)

# 每段目标大小（字符）。随 legal_max_chars 收缩：段正文 + 共享上下文块要同时放进发送预算。
SEGMENT_TARGET = 3000
# 共享上下文各部分上限（字符）。合计 <= 1800，给签约背景/OCR 块留出预算（上下文块总共最多占预算一半）。
_CTX_HEADER, _CTX_DEFS, _CTX_DIR, _CTX_ATTACH = 500, 400, 700, 200

_LEVEL_RANK = {"高": 3, "中": 2, "低": 1}
_RE_DEF_TITLE = re.compile(r"^(?:第[一二三四五六七八九十百零〇0-9]+条|\d+[\.、]?|[一二三四五六七八九十]+[、\.])?\s*"
                           r"(?:定义|释义|名词解释|术语|定义与解释)")
_RE_ATTACH_TITLE = re.compile(r"^\s*(?:附件|附表|附录|附图)[一二三四五六七八九十百零〇0-9]*\s*[：:、.\s]?")
_RE_NORM = re.compile(r"[\W_]+")


@dataclass
class OrchestratedLegalResult:
    legal: LegalReviewResult
    segments: int = 0                 # 拆了几段
    orchestrated: bool = False        # 是否真走了编排（短合同=False）
    notes: list[str] = field(default_factory=list)


def _segment_target(settings: Settings) -> int:
    return max(1500, min(SEGMENT_TARGET, settings.legal_max_chars // 2))


def _units(lines: list[str]) -> list[str]:
    """把行聚成“条款单元”：章/条/一级序号行开新单元，其下的子款（1.1、（一）、无编号续行）并入同一单元，
    避免分段把一个条款与其子款拆到两段（上下文丢失）。"""
    units: list[list[str]] = []
    for ln in lines:
        t = ln.strip()
        if not t:
            continue
        no, level = clause_no_level(t)
        if no and level <= 2 or not units:
            units.append([t])
        else:
            units[-1].append(t)
    return ["\n".join(u) for u in units]


def _segment(full_text: str, target: int = SEGMENT_TARGET) -> list[str]:
    """把长合同按条款边界切段（不切断条款），每段约 target 字符；单个条款超 1.5×target 时才按行拆开。"""
    units = _units(full_text.splitlines())
    pieces: list[str] = []
    for u in units:
        if len(u) <= target * 1.5:
            pieces.append(u)
        else:
            pieces.extend(ln for ln in u.split("\n") if ln.strip())
    segs: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for t in pieces:
        if cur and cur_len + len(t) > target:
            segs.append("\n".join(cur))
            cur, cur_len = [], 0
        cur.append(t)
        cur_len += len(t)
    if cur:
        segs.append("\n".join(cur))
    return [x for x in segs if x.strip()]


def _header_context(full_text: str, max_chars: int = 400) -> str:
    """合同首部摘要（标题+签约主体），分段时注入每段，防丢失甲乙方身份与核心标的背景（R-09）。"""
    head = (full_text or "").strip()[:max_chars]
    return f"【合同首部背景摘要（供跨段参考）】\n{head}" if head else ""


def _shared_context(full_text: str) -> str:
    """分段共享上下文（R-09）：首部（标题/双方）+ 定义条款 + 全文条款标题目录 + 附件清单。

    只给结构信息，不是审查对象：块首明示“不在本段审查范围”，防模型对目录/首部重复出风险。
    各部分有字符上限，合计约 1800 字。取不到的部分省略，不猜。
    """
    joined, clauses = split_clauses((full_text or "").splitlines())
    parts = [_header_context(joined, _CTX_HEADER)]

    for c in clauses:
        first = c.text.strip().split("\n")[0]
        if _RE_DEF_TITLE.match(first) and len(first) <= 40:
            seg = joined[c.char_span[0]:c.char_span[0] + _CTX_DEFS].strip()
            parts.append(f"【定义条款（节选）】\n{seg}")
            break

    titles = []
    for c in clauses:
        if c.no and c.level <= 2:
            titles.append(c.text.strip().split("\n")[0][:28])
    if titles:
        d, used = [], 0
        for t in titles:
            if used + len(t) + 1 > _CTX_DIR:
                d.append("……")
                break
            d.append(t)
            used += len(t) + 1
        parts.append("【全文条款目录】\n" + "\n".join(d))

    attach = []
    for c in clauses:
        first = c.text.strip().split("\n")[0]
        if _RE_ATTACH_TITLE.match(first) and len(first) <= 40:
            attach.append(first[:30])
    if attach:
        parts.append("【附件清单】\n" + "；".join(dict.fromkeys(attach))[:_CTX_ATTACH])

    parts = [p for p in parts if p]
    if not parts:
        return ""
    return ("【全文结构（供跨段参考，不在本段审查范围；不要对本块内容单独提出风险）】\n"
            + "\n\n".join(parts) + "\n")


def _norm(s: str | None) -> str:
    return _RE_NORM.sub("", s or "")


def _rank(rk: LegalRiskOut) -> int:
    return _LEVEL_RANK.get(rk.level, 0)


@traced
def dedupe_risks(risks: list[LegalRiskOut]) -> list[LegalRiskOut]:
    """分段汇总去重（R-09）。

    1) 键 = category + 条款编号 + 议题前 20 字（均去标点空白归一）；同键保留等级最高者，等级相同保留信息更全者
       （有原文摘录、有法条依据优先）。
    2) 无原文摘录的同 category 缺失类风险只保留一条（等级最高）——分段后同一“缺失某类条款”的结论
       会在多段里各出一遍，且没有原文可对齐，只能按类归并。
    """
    def richness(rk: LegalRiskOut) -> tuple:
        return (_rank(rk), bool(rk.problematic_text), rk.grounded)

    by_key: dict[tuple, int] = {}
    kept: list[LegalRiskOut] = []
    for rk in risks:
        key = (rk.category or "other", _norm(rk.clause_ref), _norm(rk.issue)[:20])
        if key in by_key:
            i = by_key[key]
            if richness(rk) > richness(kept[i]):
                kept[i] = rk
            continue
        by_key[key] = len(kept)
        kept.append(rk)

    best_missing: dict[str, int] = {}
    drop: set[int] = set()
    for i, rk in enumerate(kept):
        if (rk.problematic_text or "").strip():
            continue
        cat = rk.category or "other"
        if cat not in best_missing:
            best_missing[cat] = i
        elif _rank(rk) > _rank(kept[best_missing[cat]]):
            drop.add(best_missing[cat])
            best_missing[cat] = i
        else:
            drop.add(i)
    return [rk for i, rk in enumerate(kept) if i not in drop]


@traced
def review_legal_orchestrated(
    retriever: LawRetriever | None,
    full_text: str,
    *,
    ctype: str | None = None,
    depth: str = "专家",
    sensitivity: Sensitivity = Sensitivity.GENERAL,
    chat=None,
    settings: Settings | None = None,
    business_context: str = "",
    ocr_context: str = "",
    known_entities=(),
    audit_db=None,
    audit_user=None,
    on_token=None,
) -> OrchestratedLegalResult:
    """长合同编排常法审查：切段→并发/逐段 review_legal（附共享上下文）→汇总裁决。短合同回退单次。

    “长”= 超过 ``settings.legal_max_chars``（单次常法发送预算）；不超即不会被截断，单次足够。
    上下文块传递：签约背景/立场每段都带（短、影响 severity 权衡）；共享上下文（首部/定义/条款目录/附件清单）
    拼在签约背景之后每段都带；OCR 区块只随第一段（附件内容只需审一次，逐段重复发只会放大 token 与重复风险）；
    ``known_entities`` 每段都传，保证各段脱敏口径一致。
    """
    settings = settings or get_settings()

    def _single() -> OrchestratedLegalResult:
        legal = review_legal(retriever, full_text, ctype=ctype, depth=depth, sensitivity=sensitivity, chat=chat,
                             audit_db=audit_db, audit_user=audit_user, on_token=on_token,
                             business_context=business_context, ocr_context=ocr_context,
                             known_entities=known_entities)
        return OrchestratedLegalResult(legal=legal, segments=1, orchestrated=False)

    if len(full_text) <= settings.legal_max_chars:
        return _single()
    segs = _segment(full_text, _segment_target(settings))
    if len(segs) <= 1:
        return _single()

    log.info("P3.1 编排常法：长合同 %d 字拆 %d 段审查", len(full_text), len(segs))
    shared = _shared_context(full_text)
    seg_biz = f"{business_context}\n{shared}" if business_context and shared else (business_context or shared)

    # on_token：各段并发产出，累加后回调总字符数（前端百分比只看累计量）。
    token_chars: dict[int, int] = {}

    def _seg_on_token(idx: int):
        if on_token is None:
            return None

        def _cb(chars: int) -> None:
            token_chars[idx] = chars
            on_token(sum(token_chars.values()))
        return _cb

    all_risks: list[LegalRiskOut] = []
    notes: list[str] = [f"长合同编排审查：合同共 {len(full_text)} 字，按条款边界拆 {len(segs)} 段分别做常法识别后汇总"
                        "（每段附首部/条款目录/附件清单，grounding 与不重叠机制不变）。"]
    overall_rank = {"高": 3, "中": 2, "低": 1, "须外部律所": 4, "需人工复核": 0}
    best_overall = "低"
    grounding_modes: set[str] = set()
    abstained_any = False
    foreign = False

    def _run_seg(idx: int, seg: str):
        return review_legal(retriever, seg, ctype=ctype, depth=depth, sensitivity=sensitivity, chat=chat,
                            audit_db=audit_db, audit_user=audit_user, on_token=_seg_on_token(idx),
                            business_context=seg_biz,
                            ocr_context=ocr_context if idx == 0 else "",
                            known_entities=known_entities, scope_label="审查分段")

    failed = 0
    results_by_idx: dict[int, LegalReviewResult] = {}
    workers = max(1, min(settings.legal_orchestrate_concurrency, len(segs)))
    if chat is None and workers > 1:
        from app.request_tracing import TraceThreadPoolExecutor as ThreadPoolExecutor

        from app.core.llm import provider_store

        with ThreadPoolExecutor(max_workers=workers) as pool:
            # 每段都是一次真的模型调用：LLM 作用域（按人取网关 key）得带进线程
            run_seg = provider_store.scoped(_run_seg)
            futs = {pool.submit(run_seg, i, seg): i for i, seg in enumerate(segs)}
            for fut, i in futs.items():
                try:
                    results_by_idx[i] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    log.warning("编排第 %d 段审查失败（跳过该段，不影响其余）：%s", i + 1, exc)
    else:
        for i, seg in enumerate(segs):
            try:
                results_by_idx[i] = _run_seg(i, seg)
            except Exception as exc:  # noqa: BLE001 - 段级异常（retriever.search 等）：跳过该段不影响其余
                failed += 1
                log.warning("编排第 %d 段审查失败（跳过该段，不影响其余）：%s", i + 1, exc)

    trunc_notes: list[str] = []
    for i in range(len(segs)):
        part = results_by_idx.get(i)
        if part is None:
            continue
        # 段内 LLM 失败：review_legal 已诚实降级为 abstained（需人工复核），如实累计并标注
        if part.overall_risk == "需人工复核" and not part.risks:
            failed += 1
        all_risks.extend(part.risks)
        grounding_modes.add(part.grounding_mode)
        abstained_any = abstained_any or part.abstained
        foreign = foreign or part.foreign_law
        # 段内正文被截断的提示要带到汇总结果（否则段被截而汇总无声）
        trunc_notes.extend(n for n in part.notes if "仅覆盖前" in n)
        if overall_rank.get(part.overall_risk, 1) > overall_rank.get(best_overall, 1):
            best_overall = part.overall_risk
    if failed:
        notes.append(f"{failed}/{len(segs)} 段未能完成自动审查（已标需人工复核，如实不静默）。")
        abstained_any = True
    notes.extend(dict.fromkeys(trunc_notes))

    deduped = dedupe_risks(all_risks)
    if len(deduped) < len(all_risks):
        notes.append(f"分段汇总去重：{len(all_risks)} 条合并为 {len(deduped)} 条。")

    gm = "library_hit" if "library_hit" in grounding_modes else (
        "web_search" if "web_search" in grounding_modes else (
            "blocked" if "blocked" in grounding_modes else "ungrounded"))
    legal = LegalReviewResult(
        overall_risk=best_overall, risks=deduped, foreign_law=foreign,
        abstained=abstained_any, notes=notes, grounding_mode=gm,
    )
    return OrchestratedLegalResult(legal=legal, segments=len(segs), orchestrated=True, notes=notes)
