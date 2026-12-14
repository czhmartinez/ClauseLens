import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import ts from "typescript";
import { expect, it } from "vitest";
import english from "./en.json";

function* components(dir: string): Generator<string> {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const file = join(dir, entry.name);
    if (entry.isDirectory()) yield* components(file);
    else if (file.endsWith(".tsx")) yield file;
  }
}

function literal(node: ts.Expression): string | undefined {
  if (ts.isStringLiteralLike(node)) return node.text;
  if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "tr" && node.arguments[0]) {
    return literal(node.arguments[0]);
  }
  return undefined;
}

it("provides an English translation for every built-in Hint text and label", () => {
  const strings = english as Record<string, string>;
  const missing: string[] = [];
  let checked = 0;
  for (const file of components(join(process.cwd(), "src"))) {
    const source = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    function visit(node: ts.Node) {
      if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && node.tagName.getText(source) === "Hint") {
        for (const prop of node.attributes.properties) {
          if (!ts.isJsxAttribute(prop) || !["text", "label"].includes(prop.name.getText(source))) continue;
          const node = prop.initializer;
          const expression = node && (ts.isJsxExpression(node) ? node.expression : node);
          if (!expression) continue;
          const key = literal(expression)?.trim().replace(/\s+/g, " ");
          if (!key || !/\p{Script=Han}/u.test(key)) continue;
          checked++;
          if (!Object.prototype.hasOwnProperty.call(strings, key) || /\p{Script=Han}/u.test(strings[key])) {
            const line = source.getLineAndCharacterOfPosition(prop.getStart(source)).line + 1;
            missing.push(`${relative(process.cwd(), file)}:${line} ${key}`);
          }
        }
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
  }
  expect(checked).toBeGreaterThan(0);
  expect(missing).toEqual([]);
});
