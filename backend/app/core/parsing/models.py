"""解析与要素抽取的数据结构。"""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel


class Clause(BaseModel):
    no: str | None = None          # "第8条" / "8.2" / "一、"
    level: int = 0
    text: str = ""
    char_span: tuple[int, int] = (0, 0)  # 在 full_text 中的字符偏移，可反查原文


class ParsedDocument(BaseModel):
    blocks: list[str] = []                 # 段落文本（按出现顺序）
    tables: list[list[list[str]]] = []     # tables[t][row][col]
    source: str = ""                       # docx | pdf | text | pdf-ocr


class PartyInfo(BaseModel):
    role: str | None = None
    name: str | None = None
    tax_id: str | None = None      # 统一社会信用代码/纳税人识别号
    address: str | None = None
    bank: str | None = None        # 开户行
    account: str | None = None     # 账号
    legal_rep: str | None = None   # 法定代表人
    handler: str | None = None     # 经办人/委托代理人
    contact: str | None = None

    def missing(self, required: list[str]) -> list[str]:
        return [f for f in required if not getattr(self, f, None)]


class AmountTable(BaseModel):
    unit_price: float | None = None    # 含税单价
    qty: float | None = None           # 数量
    net_amount: float | None = None    # 未税金额
    tax_amount: float | None = None    # 税额
    gross_amount: float | None = None  # 价税合计
    tax_rate: float | None = None      # 税率(如 0.13)
    has_rate_adjust_clause: bool = False   # = rate_adjust_mode=="untaxed_fixed"（兼容旧数据/旧调用方）
    # 税率调整条款三态：untaxed_fixed=税率调整时未税价不变（内规要求）/ taxed_fixed=含税价不因税率调整 /
    # unspecified=未约定或歧义。仅作原文事实，判定在 price_tax 执行器。
    rate_adjust_mode: Literal["untaxed_fixed", "taxed_fixed", "unspecified"] = "unspecified"
    source: str | None = None          # table | prose | llm
    # 扫描件 OCR 从价税/数量表可靠还原出的明细行。普通文本 / LLM 抽取保持空列表；
    # 确定性执行器逐行勾稽，不能只看跨行汇总后恰好相等的总数。
    line_items: list["PriceTaxLine"] = []
    # 金额一致性校验用的原文事实（纯代码抽取，供确定性执行器比对；红线1 不进 LLM 判断）：
    upper_pairs: list[dict] = []              # 同一处「小写（大写：…）」配对 [{lower, upper}]
    totals: list[dict] = []                   # 文中带合计/小计标签的金额 [{label, value, kind, currency}]
    currency_declared: str | None = None      # 合同声明的结算/计价币种（ISO 代码）

    def has_separation(self) -> bool:
        """价税分离要求：未税金额/税额/合计齐全（判定逻辑在 T3.2，本处仅供存在性参考）。"""
        return all(v is not None for v in (self.net_amount, self.tax_amount, self.gross_amount))


class PriceTaxLine(BaseModel):
    """一条 OCR 价税表行；仅在字段完整、列数严格匹配时创建。"""
    unit_price: float | None = None
    qty: float | None = None
    net_amount: float | None = None
    tax_amount: float | None = None
    gross_amount: float | None = None
    tax_rate: float | None = None


class CopiesInfo(BaseModel):
    total_copies: int | None = None
    party_copies: str | None = None
    has_signature_clause: bool = False   # 签字+盖章生效要件（独立于份数抽取）
    has_supplement_clause: bool = False  # 补充协议同等效力


class TextRepair(BaseModel):
    """文本修复点（AI 结合上下文修复 OCR/错别字，要素抽取同一轮 LLM 调用产出）。

    original 必须 exact 出自全文（`_build_repairs` 纯代码校验，校验不过即丢弃=防 LLM 编造）。
    applied=True 已应用进 cleaned_text；数字/日期类（kind=number/date）默认 False=待人工确认——
    数字改错会污染价税勾稽等确定性输入，宁多核不少错（红线1 的数据纪律：判定仍纯代码，
    修复只是输入净化，与 LLM 抽取同级）。
    """
    original: str            # 原文连续片段（exact）
    corrected: str           # 修复后片段（最小改动）
    reason: str | None = None
    kind: str = "typo"       # ocr_typo | typo | number | date | other（白名单归一）
    applied: bool = True


# 确定性规则依赖的抽取字段键（field_status 的 key）与界面用中文名
FIELD_LABELS: dict[str, str] = {
    "parties": "合同主体", "amounts": "价税金额", "sign_date": "签订日期", "expire_date": "到期日期",
    "copies": "合同份数", "signature_clause": "签署生效条款", "deposit_ratio": "保证金比例",
}


class ExtractedFacts(BaseModel):
    # extra="allow"：extracted_facts JSON 列上还有非抽取字段（key_info approval_fields、
    # 签约背景 business_context 等），model_validate 必须保留它们，否则读出-写回时静默丢失。
    model_config = {"extra": "allow"}

    parties: list[PartyInfo] = []
    amounts: AmountTable | None = None
    sign_date: date | None = None
    expire_date: date | None = None
    copies: CopiesInfo | None = None
    deposit_ratio: float | None = None
    # 付款分期事实（纯代码抽取）：{declared_count, ratios:[{label,ratio}], amounts:[{label,amount}]}
    # 判定在 deterministic/payment.py（混合规则的确定性前置校验），本字段只存值。
    payment_plan: dict | None = None
    raw_clauses: list[Clause] = []
    full_text: str = ""
    # 正文规范化/重构前的识别文本：保留原文，便于核对与回溯。
    original_text: str | None = None
    notes: list[str] = []   # 抽取说明/降级原因/LLM 抽取的算式来源（供财务核对）
    # pdf-ocr 的价税表：verified 才允许确定性执行器消费 amounts；needs_confirm 绝不拿 LLM 值冒充已勾稽。
    ocr_price_table_status: str | None = None
    # 图片 OCR 文本（RapidOCR/PP-OCR 本地）：导入 docx 内图片识别出的文字，**仅作人工核对建议**，
    # 绝不并入 full_text、绝不喂确定性执行器（红线1：确定性规则只用上面的结构化抽取字段）。
    ocr_texts: list[str] = []
    # 文本修复（AI 结合上下文修复 OCR/错别字）：original exact 出自全文、逐点可核对；
    # cleaned_text = 应用 applied=True 后的全文（None=无修复），审查链路以 cleaned_text 优先。
    text_repairs: list[TextRepair] = []
    cleaned_text: str | None = None
    # 抽取状态（机制级，F-17）：ok=抽取正常 / partial=LLM 失败后仅确定性回退抽到部分 / failed=核心要素没取到。
    # 默认 ok + 空 field_status = 旧库数据按“正常”语义加载，行为不变。
    extraction_status: Literal["ok", "partial", "failed"] = "ok"
    # 合同附件（附件核对）：每个附件的解析情况、识别类型与纯代码抽取的金额事实，结构见 services/attachments.py。
    # 附件文本**不并入 full_text**：内规/常法只审合同本体，附件只做「合同 vs 附件」的确定性比对。
    attachments: list[dict] = []
    procurement: dict = {}  # 原文中的采购字段与逐行物料，供定标单/评审表核对。
    # 友空间表单里参与三方对齐的字段值：{用途: {value, field, code}}，见 services/form_alignment.py。
    # None = 不是从友空间表单接入的合同（不做三方对齐）。
    form_fields: dict | None = None
    # 按字段：found=抽到 / absent=文中确实没有（可据此判违反）/ failed=抽取失败、真实情况未知（只能转人工）。
    # 未列出的键视为 found/absent（不是 failed）。
    field_status: dict[str, str] = {}

    def failed_fields(self, names) -> list[str]:
        """names 里状态为 failed 的字段键。"""
        return [n for n in names if self.field_status.get(n) == "failed"]
