// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from "vitest";
import english from "./en.json";
import { TYPE_GROUPS, contractTypeItems } from "../lib/contractTypes";
import { setLocale, tr, trf } from "./language";
import { GLOSSARY, glossaryLinkLabel, searchGlossary } from "../content/help/glossary";

afterEach(() => setLocale("zh"));

describe("interface localization", () => {
  it("translates command groups, preserves shortcut notation, and switches back", () => {
    setLocale("en");
    expect(tr("页面")).toBe("Page");
    expect(document.title).toBe("Contract Review & Drafting | ClauseLens");
    expect(tr("跳转")).toBe("Navigation");
    expect(tr("关键信息提炼 · 审批填报")).toBe("Key information and approval fields");
    expect(tr("⌘K / Ctrl+K 唤起 · ≥2 字搜合同记录 / 模板 / 规则 · 双层审查 · 内规优先 + 常规法律")).toContain("⌘K / Ctrl+K");
    setLocale("zh");
    expect(tr("页面")).toBe("页面");
    expect(document.documentElement.lang).toBe("zh-CN");
    expect(document.title).toBe("合同审查与起草 | ClauseLens");
  });

  it("does not translate interpolated data or change a date value", () => {
    setLocale("en");
    expect(trf("编辑模板 · __0__（v__1__）", ["保密协议", 2])).toBe("Edit template 保密协议 (v2)");
    expect(tr("2026-12-14")).toBe("2026-12-14");
  });

  it("localizes every built-in category and contract type without changing the submitted values", () => {
    const items = contractTypeItems("请选择合同类型");
    setLocale("en");
    expect(tr("请选择合同类型")).toBe("Select a contract type");
    const unselected = contractTypeItems("（不选则仅按通用判断）")[0];
    expect(unselected).toEqual({ value: "", label: "（不选则仅按通用判断）" });
    expect(tr("（不选则仅按通用判断）")).toBe("No type selected (general checks only)");
    expect(trf("只看待确认（__0__）", [0])).toBe("Pending confirmation only (0)");
    for (const { category, types } of TYPE_GROUPS) {
      expect(tr(category), category).not.toMatch(/\p{Script=Han}/u);
      for (const value of types) expect(tr(value), value).not.toMatch(/\p{Script=Han}/u);
    }
    expect(contractTypeItems("请选择合同类型")).toEqual(items);
  });

  it("uses one complete localized template for every glossary link", () => {
    setLocale("en");
    expect(glossaryLinkLabel("合同类型")).toBe("Read the glossary entry for “Contract type” →");
    expect(glossaryLinkLabel("关键信息提炼")).toBe("Read the glossary entry for “Key information extraction” →");
    for (const {term} of GLOSSARY) {
      expect(glossaryLinkLabel(term), term).not.toMatch(/\p{Script=Han}|[「」]/u);
      expect(searchGlossary(tr(term)).map(e => e.term), term).toContain(term);
    }
    setLocale("zh");
    expect(glossaryLinkLabel("合同类型")).toBe("词典详解「合同类型」→");
  });

  it("keeps the bilingual catalog free from corrupt glyphs and checks placeholders", () => {
    for (const [key, value] of Object.entries(english)) {
      expect(value, key).not.toMatch(/\p{Script=Han}|⁇|�|▁|\?\?|\.{4,}/u);
      expect(value.match(/__\d+__/gu)?.sort() ?? [], key).toEqual(key.match(/__\d+__/gu)?.sort() ?? []);
    }
  });
});
