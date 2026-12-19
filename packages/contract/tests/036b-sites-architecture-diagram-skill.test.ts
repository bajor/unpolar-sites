import { spawnSync, type SpawnSyncReturns } from "node:child_process";
import {
  cpSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");

const SCRUBBED_GIT_ENV_KEYS = [
  "GIT_DIR",
  "GIT_WORK_TREE",
  "GIT_COMMON_DIR",
  "GIT_INDEX_FILE",
  "GIT_OBJECT_DIRECTORY",
  "GIT_ALTERNATE_OBJECT_DIRECTORIES",
  "GIT_PREFIX",
] as const;

function cleanSubprocessEnv(): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...process.env };
  for (const key of SCRUBBED_GIT_ENV_KEYS) {
    Reflect.deleteProperty(env, key);
  }
  return env;
}

function runCmd(
  command: string,
  args: readonly string[],
  cwd: string = REPO_ROOT,
): SpawnSyncReturns<string> {
  return spawnSync(command, args, {
    cwd,
    env: cleanSubprocessEnv(),
    encoding: "utf-8",
  });
}

const TEMP_WORKSPACE_PATHS = [
  "Makefile",
  "LICENSE",
  "NOTICE",
  "licenses.yaml",
  "package.json",
  "pnpm-workspace.yaml",
  "skills.lock.json",
  ".agents",
  ".claude",
  ".github",
  ".githooks",
  "docs/diagrams/architecture.svg",
  "packages/contract/VERSION",
  "packages/contract/package.json",
  "packages/contract/schema",
  "packages/contract/src",
  "tools/sites",
  "tools/tests/test_036b_arch_diagram.py",
] as const;

function withTempWorkspace(run: (dir: string) => void): void {
  const dir = mkdtempSync(join(tmpdir(), "unpolar-sites-036b-"));
  try {
    for (const rel of TEMP_WORKSPACE_PATHS) {
      cpSync(join(REPO_ROOT, rel), join(dir, rel), { recursive: true, verbatimSymlinks: true });
    }
    mkdirSync(join(dir, "plugins"), { recursive: true });
    run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function extractCiJobBlock(ciYaml: string, jobName: string): string {
  const lines = ciYaml.split("\n");
  const startIdx = lines.findIndex((line) => line === `  ${jobName}:`);
  if (startIdx === -1) {
    return "";
  }
  const collected: string[] = [];
  for (let i = startIdx + 1; i < lines.length; i += 1) {
    const line = lines[i];
    if (line === undefined) {
      break;
    }
    if (/^ {2}[A-Za-z0-9_-]+:\s*$/.test(line)) {
      break;
    }
    collected.push(line);
  }
  return collected.join("\n");
}

describe("036b Sites architecture-diagram verification skill (DIAG-01)", () => {
  it("@task-036b B1 renders byte-identical SVGs matching generated docs/diagrams/architecture.svg without timestamps", () => {
    const liveFirst = runCmd("python3", ["tools/sites", "gen-arch-diagram", "--stdout"]);
    const liveSecond = runCmd("python3", ["tools/sites", "gen-arch-diagram", "--stdout"]);
    expect(liveFirst.status).toBe(0);
    expect(liveSecond.status).toBe(0);
    expect(liveFirst.stdout).toBe(liveSecond.stdout);
    expect(liveFirst.stdout).toContain('data-package="@unpolar/sites-contract"');
    expect(liveFirst.stdout).not.toMatch(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/);

    withTempWorkspace((dir) => {
      expect(runCmd("make", ["gen-arch-diagram"], dir).status).toBe(0);
      const first = runCmd("python3", ["tools/sites", "gen-arch-diagram", "--stdout"], dir);
      const second = runCmd("python3", ["tools/sites", "gen-arch-diagram", "--stdout"], dir);
      const committed = readFileSync(join(dir, "docs/diagrams/architecture.svg"), "utf-8");
      expect(first.stdout).toBe(second.stdout);
      expect(first.stdout).toBe(committed);

      const checkRes = runCmd("make", ["check-arch-diagram"], dir);
      expect(checkRes.status).toBe(0);
      expect(checkRes.stdout).toContain("check-arch-diagram: PASS");
    });
  });

  it("@task-036b B2 fails make check-arch-diagram on added workspace package without blocking check-fast or pre-commit, then passes after regeneration", () => {
    withTempWorkspace((dir) => {
      const sampleDir = join(dir, "plugins", "sample");
      mkdirSync(sampleDir, { recursive: true });
      writeFileSync(
        join(sampleDir, "package.json"),
        `${JSON.stringify({ name: "@unpolar/sites-sample", version: "1.0.0" }, null, 2)}\n`,
      );
      writeFileSync(
        join(sampleDir, "plugin.json"),
        `${JSON.stringify(
          {
            schema: 1,
            siteId: "sample",
            name: "Sample",
            matches: ["https://sample.example.com/*"],
            reads: ["post text"],
          },
          null,
          2,
        )}\n`,
      );

      const staleRes = runCmd("make", ["check-arch-diagram"], dir);
      expect(staleRes.status).not.toBe(0);
      expect(staleRes.stderr).toContain("DIAG-01");
      expect(staleRes.stderr).toContain("docs/diagrams/architecture.svg");
      expect(staleRes.stderr).toContain("@unpolar/sites-sample");

      const fastPortable = runCmd("make", ["check-fast-portable"], dir);
      expect(fastPortable.status).toBe(0);

      const makefileText = readFileSync(join(REPO_ROOT, "Makefile"), "utf-8");
      const preCommitText = readFileSync(join(REPO_ROOT, ".githooks/pre-commit"), "utf-8");
      const checkFastLine = makefileText.split("\n").find((line) => line.startsWith("check-fast:"));
      expect(checkFastLine).toBeDefined();
      expect(checkFastLine).not.toContain("check-arch-diagram");
      expect(preCommitText).not.toContain("check-arch-diagram");

      const regenRes = runCmd("make", ["gen-arch-diagram"], dir);
      expect(regenRes.status).toBe(0);

      const freshRes = runCmd("make", ["check-arch-diagram"], dir);
      expect(freshRes.status).toBe(0);
      const updatedSvg = readFileSync(join(dir, "docs/diagrams/architecture.svg"), "utf-8");
      expect(updatedSvg).toContain('data-package="@unpolar/sites-sample"');
    });
  });

  it("@task-036b B3 fails make check-arch-diagram on a new declared dependency edge until regenerated", () => {
    withTempWorkspace((dir) => {
      const sampleDir = join(dir, "plugins", "sample");
      mkdirSync(sampleDir, { recursive: true });
      const pkgPath = join(sampleDir, "package.json");
      writeFileSync(
        pkgPath,
        `${JSON.stringify({ name: "@unpolar/sites-sample", version: "1.0.0" }, null, 2)}\n`,
      );
      expect(runCmd("make", ["gen-arch-diagram"], dir).status).toBe(0);
      expect(runCmd("make", ["check-arch-diagram"], dir).status).toBe(0);

      writeFileSync(
        pkgPath,
        `${JSON.stringify(
          {
            name: "@unpolar/sites-sample",
            version: "1.0.0",
            dependencies: { "@unpolar/sites-contract": "workspace:*" },
          },
          null,
          2,
        )}\n`,
      );

      const driftRes = runCmd("make", ["check-arch-diagram"], dir);
      expect(driftRes.status).not.toBe(0);
      expect(driftRes.stderr).toContain("docs/diagrams/architecture.svg");
      expect(driftRes.stderr).toContain("@unpolar/sites-sample->@unpolar/sites-contract");

      expect(runCmd("make", ["gen-arch-diagram"], dir).status).toBe(0);
      expect(runCmd("make", ["check-arch-diagram"], dir).status).toBe(0);

      const updatedSvg = readFileSync(join(dir, "docs/diagrams/architecture.svg"), "utf-8");
      expect(updatedSvg).toContain(
        'data-from="@unpolar/sites-sample" data-to="@unpolar/sites-contract"',
      );
    });
  });

  it("@task-036b @agent B4 exposes architecture-diagram skill naming make check-arch-diagram and committed diagram path", () => {
    const canonicalSkill = join(REPO_ROOT, ".agents/skills/architecture-diagram/SKILL.md");
    const claudeSkill = join(REPO_ROOT, ".claude/skills/architecture-diagram/SKILL.md");
    expect(realpathSync(claudeSkill)).toBe(realpathSync(canonicalSkill));

    const skillText = readFileSync(canonicalSkill, "utf-8");
    expect(skillText).toMatch(/^---\n[\s\S]*name:\s*architecture-diagram\b[\s\S]*\n---/);
    expect(skillText).toContain("make check-arch-diagram");
    expect(skillText).toContain("docs/diagrams/architecture.svg");

    const helperScript = join(
      REPO_ROOT,
      ".agents/skills/architecture-diagram/scripts/verify_architecture_diagram.py",
    );
    expect(lstatSync(helperScript).mode & 0o111).toBeGreaterThan(0);

    const helperRes = runCmd("python3", [helperScript, "doctor"]);
    expect(helperRes.status).toBe(0);
    expect(helperRes.stdout).toContain("[doctor] OK (errors=0)");
  });

  it("@task-036b A1 confirms the diagram generator depends only on Python stdlib and repo-local code with zero unpolar consumer/inference/training refs", () => {
    const inspectScript = [
      "import ast, json, pathlib, sys",
      "root = pathlib.Path(sys.argv[1])",
      "files = [",
      "    root / 'tools/sites/arch_diagram.py',",
      "    root / '.agents/skills/architecture-diagram/scripts/verify_architecture_diagram.py',",
      "]",
      "non_stdlib = []",
      "for path in files:",
      "    tree = ast.parse(path.read_text(encoding='utf-8'))",
      "    for node in ast.walk(tree):",
      "        if isinstance(node, ast.Import):",
      "            for alias in node.names:",
      "                top = alias.name.split('.')[0]",
      "                if top not in sys.stdlib_module_names and top != 'tools':",
      "                    non_stdlib.append(f'{path.name}:{alias.name}')",
      "        elif isinstance(node, ast.ImportFrom):",
      "            if node.level > 0:",
      "                continue",
      "            top = (node.module or '').split('.')[0]",
      "            if top not in sys.stdlib_module_names and top != 'tools':",
      "                non_stdlib.append(f'{path.name}:{node.module}')",
      "print(json.dumps(non_stdlib))",
    ].join("\n");

    const astRes = runCmd("python3", ["-c", inspectScript, REPO_ROOT]);
    expect(astRes.status).toBe(0);
    expect(JSON.parse(astRes.stdout)).toEqual([]);

    const generatorSource = readFileSync(join(REPO_ROOT, "tools/sites/arch_diagram.py"), "utf-8");
    expect(generatorSource).not.toMatch(/unpolar-(?:inference|training|premium)/i);
    expect(generatorSource).not.toMatch(/github\.com[/:]bajor\/unpolar(?![-a-z0-9])/i);
  });

  it("@task-036b A2 fails make check-arch-diagram when committed docs/diagrams/architecture.svg is hand-edited", () => {
    withTempWorkspace((dir) => {
      const svgPath = join(dir, "docs/diagrams/architecture.svg");
      const original = readFileSync(svgPath, "utf-8");
      writeFileSync(svgPath, `${original}<!-- hand edit -->\n`);

      const editRes = runCmd("make", ["check-arch-diagram"], dir);
      expect(editRes.status).not.toBe(0);
      expect(editRes.stderr).toContain("DIAG-01");
      expect(editRes.stderr).toContain("docs/diagrams/architecture.svg");
    });
  });

  it("@task-036b A3 wires advisory arch-diagram with continue-on-error in CI without blocking ci-gate merges", () => {
    const ciYaml = readFileSync(join(REPO_ROOT, ".github/workflows/ci.yml"), "utf-8");
    const archJob = extractCiJobBlock(ciYaml, "arch-diagram");
    expect(archJob).not.toBe("");
    expect(archJob).toContain("runs-on: ubuntu-latest");
    expect(archJob).toContain("continue-on-error: true");
    expect(archJob).toContain("make check-arch-diagram");

    const ciGateJob = extractCiJobBlock(ciYaml, "ci-gate");
    expect(ciGateJob).not.toBe("");
    expect(ciGateJob).not.toContain("- arch-diagram");
  });
});
