import type { SelectItem } from "@/components/ui/Select";

export interface TypeGroup {
  category: string;
  types: string[];
}

// 注意：字符串必须与后端 ctype_index 精确一致（match_category 先精确命中）。
export const TYPE_GROUPS: TypeGroup[] = [
  { category: "原辅料采购类", types: ["OEM采购合同", "关联交易合同", "其他采购及采购费用合同", "原材料采购框架合同", "原材料采购合同"] },
  { category: "备件采购类", types: ["备件采购合同", "燃料动力采购合同"] },
  { category: "采购运输费用类", types: ["原材料采购费用合同"] },
  { category: "运输保证金", types: ["OEM采购运输保证金", "工业原料运输保证金", "专项货运保证金"] },
  { category: "资产类", types: ["固定资产", "无形资产合同"] },
  { category: "工程类", types: ["工程合同", "技改大修合同", "零星工程采购合同"] },
  { category: "销售类", types: ["主营业务战略和框架合同", "主营业务销售合同", "关联交易合同", "其他业务销售合同", "资产", "备件销售合同"] },
  { category: "劳动人力类", types: ["劳动合同", "劳务派遣合同", "非全日制/实习协议", "竞业限制协议"] },
  { category: "技术合作与许可类", types: ["技术开发合同", "技术转让合同", "专利/专有技术许可合同", "技术服务合同"] },
  { category: "保密协议(NDA)", types: ["保密协议（单向）", "保密协议（双向）"] },
  { category: "租赁类", types: ["房屋租赁合同", "设备租赁合同", "场地租赁合同", "融资租赁合同"] },
  { category: "出口贸易类", types: ["商品出口合同", "国际货物买卖合同"] },
  { category: "海外投资合资类", types: ["合资协议（JV）", "股东协议", "联合开发协议（JDA）"] },
  { category: "海外工程建设类", types: ["海外EPC工程总承包合同", "海外设计/施工/采购分包合同", "海外监理合同"] },
  { category: "服务咨询费用类", types: ["咨询服务合同", "技术/管理服务合同", "中介服务合同", "外包服务合同"] },
  { category: "融资担保类", types: ["银行授信合同", "借款合同", "保证/担保合同", "抵押/质押合同", "保函"] },
  { category: "日常通用其他类", types: ["通用商务合同", "其他未归类合同"] },
];

export const AMBIGUOUS_TYPES = ["关联交易合同"];

// 常用类型直选 chip（反馈 2，产品决策拍板 7 项）：替代 54 项下拉的首选入口；字符串同样须与 ctype_index 精确一致。
// AI 判定类型不在清单时由 IntakePage 动态追加为首 chip；「更多类型…」下拉兜底全部 54 类。
export const COMMON_TYPES = [
  "原材料采购合同",
  "OEM采购合同",
  "主营业务销售合同",
  "备件采购合同",
  "工程合同",
  "保密协议（双向）",
  "通用商务合同",
];

export const SENSITIVITIES = [
  { value: "一般国内", label: "一般国内（可走国产 API）" },
  // 2026-07 起这三档都走「合规端点」（COMPLIANT_TIER，默认 domestic=已签保密协议的国产 API），
  // 不再硬编码本地 —— 旧文案写着"只走本地"，与代码不符；给法务看的话写错比不写糟。
  // 端点具体是哪一家在「设置」页只读展示（页面上看不到就等于没法向法务交代）。
  { value: "含商业秘密", label: "含商业秘密（合规端点 · 硬脱敏外送）" },
  { value: "涉密", label: "涉密（只走合规端点 · 不降级）" },
  { value: "海外敏感", label: "外法域 · 海外敏感（只走合规端点 · 仅辅助）" },
];

/** 合同类型下拉项（按品类分组）；emptyLabel 是「不限定」选项的文案，值为 ""。 */
export function contractTypeItems(emptyLabel: string): SelectItem[] {
  return [
    { value: "", label: emptyLabel },
    ...TYPE_GROUPS.map((g) => ({ group: g.category, options: g.types.map((t) => ({ value: t, label: t })) })),
  ];
}
