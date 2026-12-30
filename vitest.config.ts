import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",
    testTimeout: 30_000,
    include: ["packages/*/tests/**/*.test.ts", "plugins/*/tests/**/*.test.ts"],
    reporters: ["default", ["json", { outputFile: "build/results/vitest-results.json" }]],
  },
});
