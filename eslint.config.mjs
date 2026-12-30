import js from "@eslint/js";
import tseslint from "typescript-eslint";

const FORBIDDEN_PLUGIN_GLOBALS = [
  { name: "browser", message: "PURE-01: site plugins and contract must not access browser.*" },
  { name: "chrome", message: "PURE-01: site plugins and contract must not access chrome.*" },
  { name: "fetch", message: "PURE-01: site plugins and contract must not perform network I/O" },
  {
    name: "XMLHttpRequest",
    message: "PURE-01: site plugins and contract must not perform network I/O",
  },
  {
    name: "localStorage",
    message: "PURE-01: site plugins and contract must not access browser storage",
  },
  {
    name: "sessionStorage",
    message: "PURE-01: site plugins and contract must not access browser storage",
  },
  {
    name: "indexedDB",
    message: "PURE-01: site plugins and contract must not access browser storage",
  },
  { name: "eval", message: "LINT-01/PURE-01: dynamic code execution is forbidden" },
];

export default tseslint.config(
  {
    ignores: ["**/dist/**", "node_modules/**", "build/**", "coverage/**", ".agents/**", "tools/**"],
  },
  js.configs.recommended,
  ...tseslint.configs.strictTypeChecked,
  {
    linterOptions: {
      noInlineConfig: true,
      reportUnusedDisableDirectives: "error",
    },
    languageOptions: {
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-new-func": "error",
      "@typescript-eslint/ban-ts-comment": [
        "error",
        {
          "ts-expect-error": true,
          "ts-ignore": true,
          "ts-nocheck": true,
        },
      ],
      "@typescript-eslint/consistent-type-imports": [
        "error",
        { prefer: "type-imports", fixStyle: "inline-type-imports" },
      ],
    },
  },
  {
    files: [
      "packages/contract/src/**/*.ts",
      "packages/site-document-engine/src/**/*.ts",
      "plugins/*/src/**/*.ts",
    ],
    rules: {
      "no-restricted-globals": ["error", ...FORBIDDEN_PLUGIN_GLOBALS],
      "no-restricted-syntax": [
        "error",
        {
          selector: "ImportExpression",
          message: "PURE-01: dynamic import() is forbidden in site contract and plugins",
        },
      ],
    },
  },
  {
    files: ["packages/contract/src/site-document/**/*.ts"],
    rules: {
      "no-restricted-globals": [
        "error",
        ...FORBIDDEN_PLUGIN_GLOBALS,
        { name: "document", message: "PURE-01: site-document validator must not access DOM APIs" },
        { name: "window", message: "PURE-01: site-document validator must not access DOM APIs" },
        { name: "DOMParser", message: "PURE-01: site-document validator must not access DOM APIs" },
        { name: "Date", message: "PURE-01: site-document validator must not access clock APIs" },
        {
          name: "performance",
          message: "PURE-01: site-document validator must not access clock APIs",
        },
        {
          name: "setTimeout",
          message: "PURE-01: site-document validator must not access timer APIs",
        },
        {
          name: "setInterval",
          message: "PURE-01: site-document validator must not access timer APIs",
        },
        {
          name: "crypto",
          message: "PURE-01: site-document validator must not access randomness/crypto globals",
        },
      ],
      "no-restricted-properties": [
        "error",
        {
          object: "Math",
          property: "random",
          message: "PURE-01: site-document validator must be deterministic (no Math.random)",
        },
      ],
      "no-restricted-syntax": [
        "error",
        {
          selector: "ImportExpression",
          message: "PURE-01: dynamic import() is forbidden in site-document validator",
        },
      ],
    },
  },
);
