import { fileURLToPath, URL } from "node:url";

import { defineConfig } from "vitest/config";

/* 单测配置独立成文件：跑测试不需要 react 插件那套 JSX/HMR 管线，
 * 顺带避开 vite.config.ts 里 base 依赖 VITE_BASE_PATH 环境变量的分支。
 *
 * 覆盖率阈值 = **棘轮**，不是目标。规则只有一条：**只许调高，不许调低**。
 * 覆盖率掉到线下 CI 直接红，于是"顺手删个测试"或"加一坨没测的新代码"会被挡住。
 *
 * 为什么前端的线这么低（12%）：features/ 下 8500 行是页面组件，
 * 刻意不追求覆盖——那里的测试成本高、抓到的缺陷少。真正保的是下面 perFile 那几个
 * 算法/安全模块，它们各自有自己的高线。整体这条线只用来防"净退化"。
 *
 * 上调时机：补完一批测试、本地跑出新数字，就把对应的线提到刚好卡住的位置。
 */
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    coverage: {
      provider: "v8",
      all: true,
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/vite-env.d.ts", "src/main.tsx"],
      reporter: ["text-summary", "json-summary"],
      thresholds: {
        // 全局净退化闸门。数字 = 写这批测试时的实测值向下取整，留一发丝的余量。
        // 实测：lines 11.11 / statements 10.90 / functions 4.51 / branches 7.58
        lines: 11,
        statements: 10,
        functions: 4,
        branches: 7,

        // 逐文件高线：这几个是算法密集 / 安全边界模块，掉了必须立刻发现。
        // 键名是文件路径（vitest 的 per-file 阈值语法）。
        "src/lib/redlineDiff.ts": { lines: 90, functions: 85 },
        "src/lib/revision.ts": { lines: 95, functions: 90 },
        "src/lib/htmlSanitize.ts": { lines: 90, functions: 90 },
        "src/lib/upload.ts": { lines: 90, functions: 90 },
        "src/app/basename.ts": { lines: 100, functions: 100 },
        "src/features/review/components/anchor.ts": { lines: 85, functions: 80 },
        "src/features/review/components/annotate.ts": { lines: 75, functions: 60 },
        "src/features/intake/deepLink.ts": { lines: 90, functions: 90 },
      },
    },
  },
});
