// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { applyTheme, readPersistedTheme } from "./apply";
import { useThemeStore, watchSystemAppearance } from "@/store/themeStore";

afterEach(() => {
  useThemeStore.getState().setMode("system");
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

it("restores the saved preference before rendering, regardless of older visual-skin values", () => {
  window.localStorage.setItem("st-design-system", "retired-skin");
  window.localStorage.setItem("st-color-mode", "dark");
  window.localStorage.setItem("clauselens-theme", "light");
  expect(readPersistedTheme()).toEqual({ designSystem: "apple", mode: "dark" });
  applyTheme();
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(document.documentElement.classList.contains("dark")).toBe(true);
});

it("reacts to system changes without overriding an explicit selection", () => {
  const query = new EventTarget() as EventTarget & { matches: boolean };
  query.matches = false;
  vi.stubGlobal("matchMedia", () => query);
  useThemeStore.getState().setMode("system");
  const cleanup = watchSystemAppearance();
  try {
    query.matches = true;
    query.dispatchEvent(new Event("change"));
    expect(useThemeStore.getState().resolvedMode).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    useThemeStore.getState().setMode("light");
    query.dispatchEvent(new Event("change"));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("st-color-mode")).toBe("light");
  } finally { cleanup(); }
});
