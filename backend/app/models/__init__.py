"""ORM 模型聚合：import 即填充 Base.metadata（供 Alembic / create_all 使用）。"""
from __future__ import annotations

from app.models.base import Base, JSONType
from app.models.clause import ClauseLibrary
from app.models.contracts import Contract, LegalRisk, ReviewRecord, RuleResult
from app.models.copilot import CopilotMessage, CopilotSession
from app.models.feedback import ReviewFeedback
from app.models.law import EMBEDDING_DIM, LawChunk
from app.models.rules import (ContractType, FormCtypeMap, FormFieldMap, Rule, RuleCategory, RuleChangeLog,
                              WatermarkReference)
from app.models.system import AppSetting, AuditLog, EvalCase, EvalRun, ProviderOverride, UserAccount
from app.models.template import ContractTemplate
from app.models.opinion_template import OpinionSubtype, OpinionTemplate, OpinionTemplateRevision
from app.models.webhook import WebhookSubscription

__all__ = [
    "Base", "JSONType",
    "RuleCategory", "Rule", "ContractType", "FormCtypeMap", "FormFieldMap", "RuleChangeLog", "WatermarkReference",
    "Contract", "ReviewRecord", "RuleResult", "LegalRisk",
    "CopilotSession", "CopilotMessage",
    "LawChunk", "EMBEDDING_DIM",
    "AppSetting", "AuditLog", "EvalCase", "EvalRun", "ProviderOverride", "UserAccount",
    "ClauseLibrary", "ReviewFeedback", "WebhookSubscription",
    "ContractTemplate",
    "OpinionSubtype", "OpinionTemplate", "OpinionTemplateRevision",
]
