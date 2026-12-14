"""data：清空系统按模板批量生成的 standard_position（谈判立场）

背景（2026-10-24 产品决策拍板「全部清空」）：此前「一键初始化立场」按规则名称关键字用 6 个模板
批量生成 287 条立场（含预付比例、违约金日费率、仲裁机构等未经法务确认的具体数字），
却被起草「贴立场」、审查「按公司立场生成建议稿」、首页就绪度当作法务立场使用（红线3）。
立场库只能由法务逐条填写；缺失时各功能按「立场为空」降级提示。

只清除与模板生成结果**逐字相同**的立场：法务手工填写或改过的立场内容不同，保留不动。
_template_position 是当时模板函数的原样快照（函数本体已从代码中删除），仅作比对基准。
不可逆：downgrade 不回填（回填即重新编造立场）。

Revision ID: 0025
Revises: 0024
Create Date: 2026-10-24
"""
from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: Union[str, None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _template_position(cid: str, name: str) -> dict:
    is_sell = cid in ("cat07", "cat12")
    role_stance = "卖方/供货方保护" if is_sell else "买方/采购方保护"
    if "付款" in name:
        return {
            "立场": role_stance,
            "主张条款": ("先款后货或预付不低于30%、发货前付清全款" if is_sell
                        else "货到验收合格且收到合规增值税专票后30-60日内分期支付，预付款不超过30%"),
            "可让渡": ("给予核心客户不超过30天账期并配足额信用证/银行承兑汇票" if is_sell
                      else "分阶段里程碑付款，尾款/质保金比例不低于10%"),
            "底线": ("禁止无担保放账或背靠背付款条件" if is_sell
                    else "禁止无交付/无验收前提下100%全额预付"),
        }
    if "价税" in name or "发票" in name:
        return {
            "立场": "财税合规",
            "主张条款": "明确含税单价、未税金额、适用税率、增值税额及价税合计，开具合法有效增值税专用发票；国家税率调整时按未税价不变、税额相应调整执行",
            "可让渡": "咨询/小额服务类供应商确系小规模纳税人的，经财务核准可接受增值税普通发票并相应扣减含税总价",
            "底线": "三向算术勾稽必须零差额闭合，禁止虚开或发票类型不明",
        }
    if "争议" in name or "管辖" in name:
        return {
            "立场": "主场管辖优先",
            "主张条款": "协商不成提交我方（本组织或签约分子公司）住所地有管辖权的人民法院诉讼解决",
            "可让渡": "提交北京仲裁委员会、中国国际经济贸易仲裁委员会（CIETAC）或原告所在地法院管辖",
            "底线": "禁止约定单一对方住所地法院管辖，禁止或裁或审无效管辖条款",
        }
    if "知识产权" in name or "成果" in name:
        return {
            "立场": "定制成果归我方",
            "主张条款": "我方付费定制开发的成果、报告、模型及衍生知识产权归我方所有；对方既有底层工具授予我方及关联公司永久免费使用许可，并承担第三方侵权兜底赔偿",
            "可让渡": "通用方法论及乙方固有产品知识产权归乙方，定制交付物所有权及集团内部永久使用权归我方",
            "底线": "禁止约定我方付费定制成果归乙方独占且限制我方内部复用，禁止免除乙方知识产权侵权担保责任",
        }
    if "违约" in name or "解除" in name or "赔偿" in name:
        return {
            "立场": "权责对等与救济闭环",
            "主张条款": "双方违约责任对等，逾期履约按日千分之三计付违约金；累计逾期满15日我方有权单方解除合同并要求赔偿全部实际损失（含律师费、诉讼费）",
            "可让渡": "日违约金万分之五至千分之一，违约金上限设为合同总价的20%-30%",
            "底线": "禁止单方免除对方违约责任或仅设我方逾期付款违约金而无对方逾期交付/服务不合格违约责任",
        }
    return {
        "立场": role_stance,
        "主张条款": f"严格落实「{name}」内控要求，明确双方权责边界、量化履行标准与救济路径",
        "可让渡": "在风险可控且权责对等的前提下，接受行业通行替代保障表述或补充协议确认",
        "底线": "不得缺失核心风控要件或出现显失公平、单方免除对方核心义务的条款",
    }


def _as_obj(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def upgrade() -> None:
    conn = op.get_bind()
    rule = sa.table("rule", sa.column("id", sa.String), sa.column("category_id", sa.String),
                    sa.column("name", sa.String), sa.column("standard_position", sa.JSON))
    rows = conn.execute(sa.select(rule.c.id, rule.c.category_id, rule.c.name, rule.c.standard_position)).all()
    for rid, cid, name, pos in rows:
        if pos is None:
            continue
        if _as_obj(pos) == _template_position(cid or "", name or ""):
            conn.execute(sa.update(rule).where(rule.c.id == rid).values(standard_position=sa.null()))


def downgrade() -> None:
    pass
