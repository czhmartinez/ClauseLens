"""AI 副驾服务（T6）：划选即问 → 动作路由 → 复用规则/RAG/LLM，守同一套边界。"""
from __future__ import annotations

from app.request_tracing import traced

import json

from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.legal.retriever import LawRetriever
from app.db import release_conn
from app.core.legal.reviewer import detect_foreign_law
from app.core.llm.router import Sensitivity, select_provider
from app.core.rules.repository import RuleRepository
from app.schemas.copilot import Citation, CopilotReply, CopilotRequest


def _sensitivity(value: str) -> Sensitivity:
    try:
        return Sensitivity(value)
    except ValueError:
        return Sensitivity.GENERAL


class CopilotService:
    def __init__(self, db: Session, retriever: LawRetriever | None = None, chat=None, settings=None) -> None:
        self.db = db
        self.retriever = retriever
        self.settings = settings or get_settings()
        # agent 模式（openai_sdk）：副驾 LLM 改走 agent，可主动调 web_search_law 查法条。
        # Bounded Agent：find_legal 的 retriever grounding、find_internal 的 rule_id grounding 全不变；
        # 默认 off → chat=None → 现有路径，零行为变化。
        if chat is None and self.settings.agent_mode in ("openai_sdk", "claude_sdk"):
            from app.core.agent import get_agent_backend
            chat = get_agent_backend(self.settings).as_chat(kind="copilot", tool_names=("search_law",))
        self._chat = chat
        # 每次 handle() 重算的脱敏上下文（占位符 mapping/类别/指纹/档位）；空 mapping=未脱敏。
        self._redact_map: dict[str, str] = {}
        self._redact_kinds: list[str] = []
        self._redact_ref: str = ""
        self._redact_profile: str = ""

    # ---------- 入口 ----------
    @traced
    def handle(self, req: CopilotRequest) -> CopilotReply:
        sens = _sensitivity(req.sensitivity)
        decision, provider = select_provider(sens)  # 守护：涉密/海外敏感→本地
        # 红线2 脱敏外送（探索2）：选区/全文含可定位标识，外发启用的外部端点自动 all_external
        # 硬档脱敏；LLM 输出（content/revised/rationale）按 mapping 还原；mapping 落审计。
        from app.core.llm.router import maybe_redact
        send_selection, m_sel, k_sel, r_sel = maybe_redact(sens, req.selection or "", provider=provider)
        send_full_text, m_ctx, k_ctx, r_ctx = maybe_redact(sens, req.context.full_text or "", provider=provider)
        self._redact_map = {**m_sel, **m_ctx}
        self._redact_kinds = list(dict.fromkeys(k_sel + k_ctx))
        self._redact_ref = r_sel or r_ctx
        self._redact_profile = ("all_external" if (provider.is_external and provider.enabled)
                                else "base") if self._redact_map else ""
        handler = {
            "rewrite": self._rewrite,
            "find_internal": self._find_internal,
            "find_legal": self._find_legal,
            "explain": self._explain,
            "ask": self._ask,
        }[req.action]
        reply = handler(req, sens, send_selection, send_full_text)
        reply.route = decision.tier.value
        reply.model = provider.model   # 显示实走的具体模型（不是档位名）
        if self._redact_map:
            try:
                from app.core.llm.redactor import persist_mapping
                persist_mapping(self.db, self._redact_ref, self._redact_map,
                                self._redact_kinds, self._redact_profile)
            except Exception:  # noqa: BLE001 - 审计落库失败不阻断副驾主流程
                import logging
                logging.getLogger(__name__).warning("copilot 脱敏 mapping 审计落库失败（不影响结果）",
                                                    exc_info=True)
        return self._guard(reply, req)

    def _call(self, messages, sens: Sensitivity, *, json_mode: bool = False) -> str:
        # json_mode 只在确实要 JSON 输出的动作（rewrite/find_internal，prompt 已含 "JSON"）开启。
        # 纯文本动作（explain/ask）绝不开：DeepSeek 等 json 模式强制 prompt 含 "json"，否则 400（坑点提问即此）。
        if self._chat is not None:
            return self._chat(messages, sens)
        from app.core.llm import provider_store

        _, provider = select_provider(sens)
        client = provider_store.client_for(provider)
        return client.chat(messages, json_mode=json_mode)

    def _restore_out(self, text: str) -> str:
        """输出还原：占位符→原值（仅服务端）。"""
        from app.core.llm.redactor import restore
        return restore(text, self._redact_map) if self._redact_map else text

    # ---------- 动作 ----------
    def _rewrite(self, req, sens, sel, _ctx) -> CopilotReply:
        rules = self._category_rules(req)
        release_conn(self.db)
        playbook = "；".join(r.name for r in rules[:8]) or "（无）"
        sys = ("你是懂本组织公司立场的合同改写助手。按用户意图改写选中条款（更清晰/更严谨/更利于我方/"
               "补全缺失要素/使其符合公司内规），只改这段，不做法律意见。返回 JSON{\"revised\":\"...\",\"rationale\":\"...\"}")
        usr = f"公司相关内规(立场参考)：{playbook}\n用户意图：{req.user_prompt or '更利于我方且清晰严谨'}\n选中条款：\n{sel or ''}"
        try:
            data = json.loads(self._call([{"role": "system", "content": sys}, {"role": "user", "content": usr}], sens, json_mode=True))
            revised = self._restore_out(str(data.get("revised", "") or ""))
            rationale = self._restore_out(str(data.get("rationale", "") or ""))
            content = f"改写：{revised}\n理由：{rationale}"
        except Exception as exc:  # noqa: BLE001
            return CopilotReply(action=req.action, content=f"改写失败，转人工：{exc}", needs_human_review=True)
        # revised/rationale 结构化返回，供前端「应用到起草」精确替换选区（FR-4.10-12）。
        return CopilotReply(action=req.action, content=content, revised=revised, rationale=rationale)

    def _find_internal(self, req, sens, sel, _ctx) -> CopilotReply:
        cat = req.context.matched_category
        if not cat:
            return CopilotReply(action=req.action, content="未匹配到相关内规（该合同类型暂无对应内规）。")
        rules = RuleRepository(self.db).list_rules(category_id=cat, enabled_only=True)
        valid = {r.id: r for r in rules}
        candidates = "\n".join(f"[{r.id}] {r.name}：{r.condition}" for r in rules)
        release_conn(self.db)
        sys = ("从给定公司内规候选中，挑出与选中文本相关/可能违反的规则。只能引用给定的 rule_id，严禁编造。"
               "返回 JSON{\"items\":[{\"rule_id\":\"...\",\"status\":\"违反|需确认|通过\",\"reason\":\"...\",\"remediation\":\"...\"}]}")
        usr = f"候选内规：\n{candidates}\n\n选中文本：\n{sel or ''}"
        try:
            data = json.loads(self._call([{"role": "system", "content": sys}, {"role": "user", "content": usr}], sens, json_mode=True))
        except Exception as exc:  # noqa: BLE001
            return CopilotReply(action=req.action, content=f"判定失败，转人工：{exc}", needs_human_review=True)

        citations, lines = [], []
        for it in data.get("items", []):
            rid = it.get("rule_id")
            if rid not in valid:  # grounding：丢弃编造的 rule_id
                continue
            r = valid[rid]
            citations.append(Citation(kind="rule", ref=rid, name=r.name,
                                      detail=self._restore_out(it.get("reason") or "")))
            lines.append(f"{r.name}（{it.get('status','需确认')}）：{self._restore_out(it.get('reason',''))}")
        if not citations:
            return CopilotReply(action=req.action, content="未匹配到相关内规。")
        return CopilotReply(action=req.action, content="命中内规：\n" + "\n".join(lines), citations=citations)

    def _find_legal(self, req, sens, sel, ctx) -> CopilotReply:
        # 外法域检测必须用**脱敏前原文**（req.selection）：NER/脱敏会把「英国/伦敦」等地名占位，
        # 若在脱敏文本上检测会漏判外法域（2026-09-18 回归实证）。脱敏文本（sel/ctx）仅供外发 LLM。
        raw_text = req.selection or req.context.full_text
        if detect_foreign_law(raw_text):
            return CopilotReply(action=req.action, needs_human_review=True,
                                content="该条款涉及外国法，AI 不出实质法律结论，请转外部律所。")
        if self.retriever is None:
            return CopilotReply(action=req.action, content="未配置法条检索器。", needs_human_review=True)
        # 检索仍用原文（本地嵌入不出境）；retriever 只读本地法条库，无 LLM 外发面。
        orig_text = req.selection or req.context.full_text
        hits = self.retriever.search(orig_text, top_k=5)
        if not hits:
            return CopilotReply(action=req.action, content="未检索到相关法条。")
        citations = [Citation(kind="law", ref=h.article_no or str(h.chunk_id), name=h.law_name, detail=h.text) for h in hits]
        content = "检索到相关法条：\n" + "\n".join(f"{h.law_name} {h.article_no or ''}：{h.text}" for h in hits)
        return CopilotReply(action=req.action, content=content, citations=citations)

    def _explain(self, req, sens, sel, _ctx) -> CopilotReply:
        release_conn(self.db)
        sys = "用通俗中文解释选中条款的含义与对我方的影响，面向无法律背景的业务人员，不做法律意见。返回纯文本。"
        content = self._safe_text([{"role": "system", "content": sys}, {"role": "user", "content": sel or ""}], sens)
        return CopilotReply(action=req.action, content=self._restore_out(content))

    def _ask(self, req, sens, sel, ctx) -> CopilotReply:
        release_conn(self.db)
        ctx_text = ""
        if req.scope != "general":
            ctx_text = f"合同摘要：{ctx[:2000]}\n"
        messages = [{"role": "system", "content": "你是合同业务助手。基于所给合同上下文回答；涉及法律问题不下终局结论。返回纯文本。"}]
        messages += list(req.context.history)
        messages.append({"role": "user", "content": ctx_text + (req.user_prompt or sel or "")})
        content = self._safe_text(messages, sens)
        return CopilotReply(action=req.action, content=self._restore_out(content))

    # ---------- 工具 ----------
    def _safe_text(self, messages, sens) -> str:
        try:
            return self._call(messages, sens)
        except Exception as exc:  # noqa: BLE001
            return f"生成失败，转人工：{exc}"

    def _category_rules(self, req):
        cat = req.context.matched_category
        return RuleRepository(self.db).list_rules(category_id=cat, enabled_only=True) if cat else []

    def _guard(self, reply: CopilotReply, req: CopilotRequest) -> CopilotReply:
        reply.disclaimers.append("本回答由 AI 生成，供参考。")
        if req.action in ("find_legal", "ask"):
            reply.disclaimers.append("不构成法律意见；涉及法律问题以法务/外部律所为准。")
        if detect_foreign_law((req.selection or "") + req.context.full_text):
            reply.disclaimers.append("涉及外法域，请经法务及外部律所确认。")
            reply.needs_human_review = True
        return reply
