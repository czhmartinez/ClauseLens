"""合同修订起草服务（重构）。

输入：合同模板/原文 + 修订意见(含内规/常法审核结果、法务意见) + 关键核心要点。
输出：修订后的完整合同 + 改动清单(changes) + 未落实/需人工项(open_items)。综合内规合规与
公司 playbook 立场。

红线：① 经 router 分级路由(涉密本地)；② 立场仅来自 standard_position，空则降级标注、不编造；
③ 涉外法域只搭框架、标须外部律所；④ 固定免责。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
import logging
import re

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.legal.reviewer import detect_foreign_law
from app.core.llm.router import Sensitivity, select_provider
from app.core.rules.ctype_match import match_category
from app.core.rules.repository import RuleRepository
from app.db import release_conn
from app.schemas.draft import DRAFT_DISCLAIMER, STANCE_LABEL, DraftReply, DraftRequest

logger = logging.getLogger(__name__)

FOREIGN_CATEGORIES: frozenset[str] = frozenset({"cat12", "cat13", "cat14"})
_STANCE_GUIDE: dict[str, str] = {
    "pro_us": "立场=偏我方：在合法合规且不超出【公司立场参考】前提下，条款适度向我方（本组织）有利。",
    "neutral": "立场=中性：条款公平中立，均衡双方权利义务。",
}


def _sensitivity(value: str) -> Sensitivity:
    try:
        return Sensitivity(value)
    except ValueError:
        return Sensitivity.GENERAL


class DraftService:
    def __init__(self, db: Session, chat=None, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or get_settings()
        # agent 模式（openai_sdk）：起草 LLM 改走 agent，可主动调 web_search_law 补法条依据。
        # Bounded Agent：playbook/grounding/外法域守护全不变；默认 off → chat=None → 现有路径。
        if chat is None and self.settings.agent_mode in ("openai_sdk", "claude_sdk"):
            from app.core.agent import get_agent_backend
            chat = get_agent_backend(self.settings).as_chat(kind="draft", tool_names=("search_law",))
        self._chat = chat

    @traced
    def draft(self, req: DraftRequest) -> DraftReply:
        sens = _sensitivity(req.sensitivity)
        decision, provider = select_provider(sens)  # 红线2 守护

        if not (req.template or "").strip():
            return DraftReply(
                ctype=req.ctype, stance=req.stance, needs_human_review=True,
                disclaimers=[DRAFT_DISCLAIMER, "未提供合同模板/原文：修订起草需要基础文本，请粘贴或上传模板。"],
                model=provider.name, route=decision.tier.value,
            )

        category_id = None
        if req.ctype.strip():
            match = match_category(self.db, req.ctype, relation=req.relation)
            if match.ambiguous:
                return DraftReply(
                    ctype=req.ctype, stance=req.stance, ambiguous=True, candidates=match.candidates,
                    playbook_status=match.reason, disclaimers=[DRAFT_DISCLAIMER],
                    model=provider.name, route=decision.tier.value,
                )
            category_id = match.category_id

        positions, compliance, missing = self._playbook(category_id)
        picked = self._picked_redlines(req, category_id)
        # 上面的读（match_category / _playbook / _picked_redlines）已把要的数据全取出；起草那次 LLM 是
        # 300 秒级，事务不能带着进去（见 db.release_conn —— 全部长阶段边界都用它，便于 grep）。
        release_conn(self.db)
        reply = self._generate(req, sens, category_id, positions, compliance, missing, provider=provider,
                               picked_redlines=picked)
        reply.model = provider.name
        reply.route = decision.tier.value
        reply.redlines_applied = [r.name for r in picked]
        return self._guard(reply, req, category_id)

    def _picked_redlines(self, req: DraftRequest, category_id):
        """起草页红线卡勾选的规则：服务端按「匹配类别 + 启用」重新解析（客户端只选 id，
        内容以规则库为准=红线3；他类/停用/不存在的 id 静默剔除，不报错打断起草）。 capped 20。"""
        ids = [x for x in dict.fromkeys(req.redline_rule_ids or []) if x][:20]
        if not ids or not category_id:
            return []
        from sqlalchemy import select

        from app.models.rules import Rule
        rows = self.db.execute(select(Rule).where(Rule.id.in_(ids))).scalars().all()
        by_id = {r.id: r for r in rows}
        return [by_id[i] for i in ids
                if i in by_id and by_id[i].enabled and by_id[i].category_id == category_id]

    def _playbook(self, category_id):
        if not category_id:
            return [], [], []
        rules = RuleRepository(self.db).list_rules(category_id=category_id, enabled_only=True)
        positions, compliance, missing = [], [], []
        for r in rules:
            if r.standard_position:
                positions.append((r.id, r.name, r.standard_position))
            else:
                missing.append(r.name)
            compliance.append((r.id, r.name, r.condition, r.remediation))
        return positions, compliance, missing

    def _generate(self, req, sens, category_id, positions, compliance, missing, provider=None,
                  picked_redlines=None) -> DraftReply:
        # 红线2 脱敏外送（探索2）：只对用户四段合同内容（原合同/修订意见/要点/额外指令）脱敏——
        # playbook/合规要点是公司立场与内规（非对手方秘密），不进脱敏面。外发启用的外部端点
        # 自动 all_external 硬档；LLM 输出（draft_text/changes/open_items）按 mapping 还原。
        from app.core.llm.router import maybe_redact

        def _rd(text: str) -> tuple[str, dict[str, str], list[str], str]:
            if not (text or "").strip():
                return text or "", {}, [], ""
            return maybe_redact(sens, text, provider=provider)

        s_template, m_tpl, k_tpl, r_tpl = _rd(req.template)
        s_revisions, m_rev, k_rev, r_rev = _rd(req.revisions)
        s_key_points, m_kp, k_kp, r_kp = _rd(req.key_points)
        s_instructions, m_ins, k_ins, r_ins = _rd(req.instructions)
        redact_map = {**m_tpl, **m_rev, **m_kp, **m_ins}
        redact_kinds = list(dict.fromkeys(k_tpl + k_rev + k_kp + k_ins))
        redact_ref = next((r for r in (r_tpl, r_rev, r_kp, r_ins) if r), "")
        # profile：外发启用的外部端点时 maybe_redact 自动 all_external 硬档；
        # 否则仅 requires_redaction（含商业秘密+允许脱敏走国产）时 base。
        if redact_map:
            redact_profile = "all_external" if (
                provider is not None and getattr(provider, "is_external", False)
                and getattr(provider, "enabled", True)
            ) else "base"
        else:
            redact_profile = ""

        valid_pos = {pid for pid, _, _ in positions}
        scenario = getattr(req, "scenario", None)
        if positions:
            # pos_text 按场景解析立场（多场景规则只放当前业态立场，不泄露其他场景，红线3）。
            from app.services.position_negotiator import resolve_position
            pos_text = "\n".join(
                f"[{pid}] {name}：{json.dumps(resolve_position(sp, scenario) or sp, ensure_ascii=False)}"
                for pid, name, sp in positions)
            playbook_status = f"已注入 {len(positions)} 条公司立场（playbook）。"
        else:
            pos_text = "（空）"
            playbook_status = ("⚠️ playbook 立场库为空：未体现本组织特定立场，本次按通用公平条款修订；"
                               "待 playbook 填充后可升级为「贴立场」。")
        # P3.2 自主红线+立场协商：把 playbook 立场转成"红线主张+可让渡+底线"谈判策略注入。
        # 纯代码组装（不新增幻觉面），缺失项如实标注（红线3）。
        # scenario（业态场景）：多场景规则取当前业态立场（position_negotiator.resolve_position）。
        from app.services.position_negotiator import build_strategy, strategy_prompt_block
        strategy = build_strategy(positions, scenario=scenario)
        strategy_text = strategy_prompt_block(strategy)
        comp_text = "\n".join(
            f"[{cid}] {name}：{cond}" + (f"（整改向：{rem}）" if rem else "")
            for cid, name, cond, rem in compliance[:30]
        ) or "（无）"

        # 起草页红线卡：用户逐项勾选的高危内规（服务端已重解析）。内容=内规要求（非对手方秘密），
        # 与【内规合规要点】同级不进脱敏面；有 playbook 立场的一并带出（按场景解析）。
        picked_redlines = picked_redlines or []
        if picked_redlines:
            from app.services.position_negotiator import resolve_position as _resolve_pos
            redline_text = "\n".join(
                f"- {r.name}：{(r.condition or '')[:150]}"
                + (f"（公司立场：{json.dumps(_resolve_pos(r.standard_position, getattr(req, 'scenario', None)) or r.standard_position, ensure_ascii=False)}）"
                   if r.standard_position else "")
                for r in picked_redlines)
            redline_block = f"【必须守住的红线 · 用户逐项确认】\n{redline_text}\n\n"
        else:
            redline_block = ""
        # 产品决策 #8：修订稿要"完全基于原稿/原格式逐处改写"，像顶级大所律师的红线稿；
        # 不要整篇重写、不要前缀寒暄、不要 markdown，标注规则在 system 里明确，鲁棒解析在 _loads_json 里兜底。
        sys = (
            "你是示例组织（合同甲方）聘请的世界顶级大所执业律师，正在出具合同修订红线稿。\n"
            "**任务**：以【原合同】全文为底稿，按【修订意见】逐处改写——保留原稿的全部条款编号、章节结构、原文措辞，"
            "只对需要修订的部分做最小必要改动；输出的 draft_text 必须是一份独立可读的合同全文，"
            "不要省略未改动的条款、不要列问题清单。\n"
            "**红线标注规则（务必逐字遵守，前端依赖此格式渲染）**：\n"
            "  ① 对原句的修改：保留原文措辞，在其后紧跟【修订：……】给出修订后的完整句/段；不要直接改写原文。\n"
            "  ② 对原句的删除：在被删段后紧跟【删除：理由】，不要直接抹掉原文。\n"
            "  ③ 新增整条条款：用【新增条款】标题…【/新增条款】包裹；插入到最合理的位置（如对应主题章节末尾），并在新条款编号后注明（新增）。\n"
            "  ④ 在条款内部的局部补充：用【新增：……】插在原文之间，不脱离上下文。\n"
            "  ⑤ 含义/格式重要但未变的关键条款不要改、不要加批注。\n"
            "**硬性约束**：\n"
            "  - 不臆造主体/金额/日期/法条编号；缺失要素用【待补充：字段名】占位。\n"
            + ("  - 输入文本中的系统隐私占位标记（如【公司-1】、【法人-1】、【信用代码-1】、【账号-1】、【金额-1】、"
               "【手机-1】、【电话-1】、【邮箱-1】、【人名-NER1】）代表已填写的真实合同信息，"
               "在 draft_text、changes、open_items 中必须逐字原样保留，严禁擅自改写为其他公司名或【待补充】。\n"
               if redact_map else "")
            + "  - 立场只能用【公司立场参考(playbook)】里给的；playbook 为空时按通用公平条款来，并在 open_items 注明「待 playbook 立场填充」。\n"
            "  - 若提供了【我方谈判策略】：按「主张」出最优红线修订，并在 changes 里注明该条的「可让渡空间」与「底线」（供谈判参考；底线不可突破，触及底线标「须人工」）。\n"
            "  - 不得违反【内规合规要点】的任何红线。\n"
            + ("  - 【必须守住的红线 · 用户逐项确认】是用户确认不可突破的内规要求，逐条遵守，"
               "并在 changes 里说明每条如何落实（落实不了的在 open_items 如实说明）。\n"
               if redline_block else "")
            + "  - 涉外法域条款仅搭框架，并在 open_items 列「须外部律所」。\n"
            "**输出格式（仅 JSON、不要 markdown 围栏、不要任何前后缀文字）**：\n"
            "{\"draft_text\":\"…合同全文，含上述红线标注…\","
            "\"changes\":[\"逐条说明做了哪些修订（对应到原条款编号或位置）\"],"
            "\"open_items\":[\"未落实/需人工/须外部律所/待 playbook 立场填充 的点\"]}"
        )
        usr = (
            f"合同类型：{req.ctype or '（未指定）'}　{_STANCE_GUIDE[req.stance]}\n"
            f"额外指令：{s_instructions or '（无）'}\n\n"
            f"【原合同】\n{(s_template or '')[:14000]}\n\n"
            f"【修订意见 · 必须逐条落实】\n{(s_revisions or '（无）')[:5000]}\n\n"
            f"【关键核心要点】\n{(s_key_points or '（无）')[:2000]}\n\n"
            f"{redline_block}"
            f"【公司立场参考 / playbook】\n{pos_text}\n\n"
            f"{strategy_text}\n\n"
            f"【内规合规要点】\n{comp_text}\n\n"
            "请直接输出 JSON。"
        )

        # _call 内部已对 agent 异常做降级直连，这里再加一层"非法 JSON 兜底解析 + 一次重试"：
        # ① 第一次正常调用；② 解析失败用 _loads_json 宽松提取；③ 仍失败则简化 prompt 重试一次。
        data: dict | None = None
        last_err: str | None = None
        for attempt in (1, 2):
            try:
                raw = self._call(
                    [{"role": "system", "content": sys if attempt == 1 else sys + "\n再次提醒：只输出 JSON，不要任何 markdown 或前缀文字。"},
                     {"role": "user", "content": usr}],
                    sens,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = f"调用失败：{exc}"
                logger.warning("draft generate _call 失败（尝试 %d）：%s", attempt, exc)
                continue
            parsed = _loads_json(raw)
            if parsed is not None:
                data = parsed
                last_err = None
                break
            last_err = "模型返回的不是合法 JSON（已剥围栏与首尾大括号后仍解析失败）"
            logger.warning("draft generate JSON 解析失败（尝试 %d）：%s", attempt, (raw or "")[:200])

        if data is None:
            return DraftReply(
                ctype=req.ctype, stance=req.stance, matched_category=category_id,
                playbook_status=playbook_status, missing_positions=missing, needs_human_review=True,
                disclaimers=[DRAFT_DISCLAIMER, f"起草生成失败，转人工：{last_err or '未知错误'}"],
            )

        # 输出还原（占位符→原值，仅服务端）；mapping 落审计，ref_id 关联。
        from app.core.llm.redactor import restore as _restore
        draft_text = _restore(str(data.get("draft_text", "")).strip(), redact_map)
        changes = [_restore(str(x), redact_map) for x in (data.get("changes") or [])]
        open_items = [_restore(str(x), redact_map) for x in (data.get("open_items") or [])]
        reply = DraftReply(
            ctype=req.ctype, stance=req.stance, matched_category=category_id,
            draft_text=draft_text, changes=changes, open_items=open_items,
            playbook_status=playbook_status, playbook_used=sorted(valid_pos),
            missing_positions=missing, compliance_points=[cid for cid, _, _, _ in compliance],
        )
        if redact_map:
            reply.disclaimers.append(
                f"已按硬档位脱敏外送（{len(redact_kinds)} 类 {len(redact_map)} 处，ref {redact_ref}），输出已还原。")
            try:
                from app.core.llm.redactor import persist_mapping
                persist_mapping(self.db, redact_ref, redact_map, redact_kinds, redact_profile)
            except Exception as exc:  # noqa: BLE001 - 审计落库失败不阻断起草主流程，如实记日志
                logger.warning("draft 脱敏 mapping 审计落库失败（不影响结果）：%s", exc)
        if not draft_text:
            reply.needs_human_review = True
            reply.open_items.append("模型未返回有效初稿，请重试或转人工。")
        return reply

    def _guard(self, reply: DraftReply, req: DraftRequest, category_id) -> DraftReply:
        if DRAFT_DISCLAIMER not in reply.disclaimers:
            reply.disclaimers.insert(0, DRAFT_DISCLAIMER)
        joined = (req.template or "") + (req.revisions or "") + (req.key_points or "") + (req.instructions or "")
        if (category_id in FOREIGN_CATEGORIES) or detect_foreign_law(joined):
            reply.needs_human_review = True
            reply.disclaimers.append("涉及外法域：本初稿仅搭建框架，准据法/争议解决等关键条款须外部律所定稿。")
        return reply

    def _call(self, messages, sens) -> str:
        if self._chat is not None:
            return self._chat(messages, sens)
        from app.core.llm import provider_store

        _, provider = select_provider(sens)
        client = provider_store.client_for(provider)
        return client.chat(messages, json_mode=True)


def _loads_json(raw: str) -> dict | None:
    """宽松提取 LLM 返回中的 JSON：剥 ```json 围栏 → 取首尾大括号 → loads；失败返回 None。

    DeepSeek/LM Studio/Anthropic 等不同 provider 返回的 JSON 包裹方式不一致——
    直接 ``json.loads`` 容易在 markdown 围栏/前缀寒暄上挂。这里宽松提取后再校验。

    多对 ```json``` 围栏并存时（罕见，LM Studio 偶有"解释 + 一段 + 又一段"形式）取
    **最长**那对作为主体；失败再退回"首尾大括号"全局提取。
    """
    if not raw:
        return None
    s = raw.strip()
    matches = re.findall(r"```(?:json)?\s*(\{.+?\})\s*```", s, re.DOTALL)
    candidates: list[str] = []
    if matches:
        # 最长那对优先（通常是 draft_text 主体），其次按出现顺序
        candidates.extend(sorted(matches, key=len, reverse=True))
    i, j = s.find("{"), s.rfind("}")
    if i != -1 and j > i:
        candidates.append(s[i:j + 1])
    for cand in candidates:
        try:
            v = json.loads(cand.strip())
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            continue
    return None
