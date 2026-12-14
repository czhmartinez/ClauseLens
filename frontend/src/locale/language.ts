import { useSyncExternalStore } from "react";
import english from "./en.json";
export type Locale = "zh" | "en";
const labels: Record<string, string> = english;
const key = "clauselens-ui-language-v1";
let locale: Locale = typeof window !== "undefined" && window.localStorage.getItem(key) === "en" ? "en" : "zh";
const listeners = new Set<() => void>();
function syncDocumentLanguage() {
  document.documentElement.lang = locale === "en" ? "en" : "zh-CN";
  document.title = tr("合同审查与起草") + " | ClauseLens";
}
function subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; }
export function getLocale() { return locale; }
export function setLocale(value: Locale) {
  if (locale === value) return;
  locale = value;
  window.localStorage.setItem(key, value);
  syncDocumentLanguage();
  listeners.forEach(fn => fn());
}
export function useLocale() { return useSyncExternalStore(subscribe, getLocale, () => "zh"); }
export function tr<T>(text: T): T {
  if (locale !== "en" || typeof text !== "string") return text;
  const key = text.trim().replace(/\s+/g, " ");
  const direct = labels[key];
  if (direct) return direct as T;
  const numeric = key
    .replace(/^(\d+) 条 \/ (\d+) 部$/, "$1 provisions / $2 acts")
    .replace(/^(\d+\/\d+) 例$/, "$1 cases")
    .replace(/^(\d+\/\d+) 条$/, "$1 rules")
    .replace(/^启用 (\d+\/\d+) 套$/, "$1 templates active")
    .replace(/^待确认 (\d+) 条$/, "$1 pending confirmation")
    .replace(/^(\d+s\s*\/\s*\d+) 次$/, "$1 retries");
  return (numeric===key ? text : numeric) as T;
}
if (typeof document !== "undefined") syncDocumentLanguage();

/** Translate the UI pattern without translating any runtime interpolation. */
export function trf(pattern: string, values: readonly unknown[]): string {
  return tr(pattern).replace(/__(\d+)__/g, (token, index: string) => {
    const position = Number(index);
    return position < values.length ? String(values[position] ?? "") : token;
  });
}
