// @vitest-environment happy-dom
import data from "../../../backend/data/rules/rule_base.json";
import { afterEach, expect, it } from "vitest";
import { setLocale, tr } from "./language";

afterEach(() => setLocale("zh"));
it("localizes all bundled rule text without translating unknown custom text", () => {
  const values = data.categories.flatMap(({ rules }) => rules.flatMap(rule =>
    [rule.condition, rule.remediation, rule.screening_explanation].filter((s): s is string => Boolean(s))
  ));
  const original = values[0];
  expect(tr(original)).toBe(original);
  setLocale("en");
  expect(values.length).toBeGreaterThan(0);
  for (const value of values) expect(tr(value), value).not.toMatch(/\p{Script=Han}/u);
  expect(tr("用户自己添加的条文")).toBe("用户自己添加的条文");
});
