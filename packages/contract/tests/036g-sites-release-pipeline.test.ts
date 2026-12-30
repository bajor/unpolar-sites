import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");

interface ReleaseManifest {
  readonly schema_version: number;
  readonly tag: string;
  readonly commit_sha: string;
  readonly contract_version: number;
  readonly plugins: readonly {
    readonly site_id: string;
    readonly manifest_path: string;
    readonly manifest_sha256: string;
  }[];
  readonly tarball: string;
  readonly tarball_sha256: string;
  readonly tarball_sri_sha512: string;
  readonly req_tags: readonly string[];
}

function runSitesCli(args: readonly string[], cwd: string = REPO_ROOT) {
  return spawnSync("python3", [join(REPO_ROOT, "tools/sites"), ...args], {
    cwd,
    encoding: "utf-8",
  });
}

function packRelease(repo: string, outDir: string) {
  return runSitesCli([
    "--root",
    repo,
    "release-publish",
    "--out-dir",
    outDir,
    "--main-ref",
    "main",
    "--skip-build",
  ]);
}

function runCommandAsync(
  cmd: string,
  args: readonly string[],
  options: { readonly cwd: string; readonly env: NodeJS.ProcessEnv },
): Promise<{ readonly status: number | null; readonly stdout: string; readonly stderr: string }> {
  return new Promise((resolveDone, rejectErr) => {
    const child = spawn(cmd, args, { cwd: options.cwd, env: options.env });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk: Buffer) => {
      stdout += chunk.toString("utf-8");
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderr += chunk.toString("utf-8");
    });
    child.on("error", rejectErr);
    child.on("close", (status) => {
      resolveDone({ status, stdout, stderr });
    });
  });
}

function git(cwd: string, args: readonly string[]): string {
  const res = spawnSync("git", ["-c", "commit.gpgsign=false", ...args], {
    cwd,
    encoding: "utf-8",
  });
  if (res.status !== 0) {
    throw new Error(`git ${args.join(" ")} failed: ${res.stderr}`);
  }
  return res.stdout.trim();
}

function withTempDir<T>(run: (dir: string) => T): T {
  const dir = mkdtempSync(join(tmpdir(), "unpolar-sites-036g-"));
  try {
    return run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

async function withTempDirAsync<T>(run: (dir: string) => Promise<T>): Promise<T> {
  const dir = mkdtempSync(join(tmpdir(), "unpolar-sites-036g-"));
  try {
    return await run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function initReleaseFixtureRepo(root: string): string {
  mkdirSync(root, { recursive: true });
  git(root, ["init", "-q", "-b", "main"]);
  git(root, ["config", "user.name", "Release Fixture"]);
  git(root, ["config", "user.email", "release-fixture@unpolar.invalid"]);

  for (const rel of ["LICENSE", "NOTICE", "README.md", "package.json", "pnpm-workspace.yaml"]) {
    cpSync(join(REPO_ROOT, rel), join(root, rel));
  }
  const contractDst = join(root, "packages/contract");
  mkdirSync(join(contractDst, "dist"), { recursive: true });
  cpSync(join(REPO_ROOT, "packages/contract/VERSION"), join(contractDst, "VERSION"));
  cpSync(join(REPO_ROOT, "packages/contract/README.md"), join(contractDst, "README.md"));
  cpSync(join(REPO_ROOT, "packages/contract/package.json"), join(contractDst, "package.json"));
  cpSync(join(REPO_ROOT, "packages/contract/tsconfig.json"), join(contractDst, "tsconfig.json"));
  cpSync(join(REPO_ROOT, "packages/contract/schema"), join(contractDst, "schema"), {
    recursive: true,
  });
  cpSync(join(REPO_ROOT, "packages/contract/conformance"), join(contractDst, "conformance"), {
    recursive: true,
  });
  cpSync(join(REPO_ROOT, "packages/contract/data"), join(contractDst, "data"), {
    recursive: true,
  });
  cpSync(join(REPO_ROOT, "packages/contract/src"), join(contractDst, "src"), { recursive: true });
  cpSync(join(REPO_ROOT, "packages/contract/dist"), join(contractDst, "dist"), {
    recursive: true,
  });
  mkdirSync(join(root, "LICENSES"), { recursive: true });
  cpSync(join(REPO_ROOT, "LICENSES/MPL-2.0.txt"), join(root, "LICENSES/MPL-2.0.txt"));
  // Seed the disposable release fixture at VERSION=1 so v1.0.0 -> v1.1.0 / v2.0.0 transitions remain deterministic.
  writeFileSync(join(contractDst, "VERSION"), "1\n");
  writeFileSync(
    join(contractDst, "src/version.ts"),
    "export const CONTRACT_VERSION = 1 as const;\nexport type ContractVersion = typeof CONTRACT_VERSION;\n",
  );
  writeFileSync(join(contractDst, "dist/version.js"), "export const CONTRACT_VERSION = 1;\n");
  writeFileSync(
    join(contractDst, "dist/version.d.ts"),
    "export declare const CONTRACT_VERSION = 1;\nexport type ContractVersion = typeof CONTRACT_VERSION;\n",
  );
  const pkgJson = JSON.parse(readFileSync(join(contractDst, "package.json"), "utf-8")) as Record<
    string,
    unknown
  >;
  pkgJson["version"] = "1.0.0";
  writeFileSync(join(contractDst, "package.json"), `${JSON.stringify(pkgJson, null, 2)}\n`);
  mkdirSync(join(contractDst, "tests"), { recursive: true });
  writeFileSync(
    join(contractDst, "tests/sample.test.ts"),
    'import { it } from "vitest";\nit("@task-036a @REQ-SITE-CHOICE sample", () => {});\n',
  );

  git(root, ["add", "-A"]);
  git(root, ["commit", "-q", "-m", "initial contract"]);
  return git(root, ["rev-parse", "HEAD"]);
}

function sha256Hex(buf: Buffer): string {
  return createHash("sha256").update(buf).digest("hex");
}

function sriSha512(buf: Buffer): string {
  return `sha512-${createHash("sha512").update(buf).digest("base64")}`;
}

describe("036g Immutable @unpolar/sites GitHub release pipeline (REL-02)", () => {
  it("@task-036g B1 exits 0 and creates no tag or release on a docs-only merge to main", () => {
    withTempDir((dir) => {
      const repo = join(dir, "repo");
      const firstSha = initReleaseFixtureRepo(repo);
      git(repo, ["tag", "-a", "v1.0.0", "-m", "Release v1.0.0", firstSha]);

      mkdirSync(join(repo, "docs"), { recursive: true });
      writeFileSync(join(repo, "docs/notes.md"), "# Docs only\n");
      writeFileSync(join(repo, "README.md"), "# Updated docs only\n");
      git(repo, ["add", "docs/notes.md", "README.md"]);
      git(repo, ["commit", "-q", "-m", "docs only"]);

      const outDir = join(dir, "out");
      const res = packRelease(repo, outDir);
      expect(res.status).toBe(0);
      expect(res.stdout).toContain("SKIP (skip_docs_only");
      expect(git(repo, ["tag", "-l"])).toBe("v1.0.0");
      expect(() => readFileSync(join(outDir, "release.json"))).toThrow();
    });
  });

  it("@task-036g B2 bumps MAJOR to v(MAJOR+1).0.0 on contract VERSION change and rejects MINOR tagging", () => {
    withTempDir((dir) => {
      const repo = join(dir, "repo");
      const firstSha = initReleaseFixtureRepo(repo);
      git(repo, ["tag", "-a", "v1.0.0", "-m", "Release v1.0.0", firstSha]);

      writeFileSync(join(repo, "packages/contract/src/extra.ts"), "export const extra = 1;\n");
      git(repo, ["add", "packages/contract/src/extra.ts"]);
      git(repo, ["commit", "-q", "-m", "seeded deviation: unbumped contract diff"]);

      const unbumpedRes = runSitesCli([
        "--root",
        repo,
        "check-contract-version",
        "--base",
        firstSha,
        "--main-ref",
        "main",
      ]);
      expect(unbumpedRes.status).not.toBe(0);
      expect(unbumpedRes.stderr).toContain("REL-02");

      writeFileSync(join(repo, "packages/contract/VERSION"), "2\n");
      writeFileSync(
        join(repo, "packages/contract/src/version.ts"),
        "export const CONTRACT_VERSION = 2 as const;\nexport type ContractVersion = typeof CONTRACT_VERSION;\n",
      );
      const contractPkg = JSON.parse(
        readFileSync(join(repo, "packages/contract/package.json"), "utf-8"),
      ) as Record<string, unknown>;
      contractPkg["version"] = "2.0.0";
      writeFileSync(
        join(repo, "packages/contract/package.json"),
        `${JSON.stringify(contractPkg, null, 2)}\n`,
      );
      git(repo, ["add", "-A"]);
      git(repo, ["commit", "-q", "-m", "bump contract VERSION to 2"]);

      const rejectMinor = runSitesCli([
        "--root",
        repo,
        "check-contract-version",
        "--main-ref",
        "main",
        "--candidate-tag",
        "v1.1.0",
      ]);
      expect(rejectMinor.status).not.toBe(0);
      expect(rejectMinor.stderr).toContain("MINOR");
      expect(rejectMinor.stderr).toContain("v2.0.0");

      const outDir = join(dir, "out");
      const packRes = packRelease(repo, outDir);
      expect(packRes.status).toBe(0);
      expect(packRes.stdout).toContain("PACKED v2.0.0");
      const manifest = JSON.parse(
        readFileSync(join(outDir, "release.json"), "utf-8"),
      ) as ReleaseManifest;
      expect(manifest.tag).toBe("v2.0.0");
      expect(manifest.contract_version).toBe(2);
    });
  });

  it("@task-036g B3 bumps MINOR to vMAJOR.(MINOR+1).0 on plugin change without changing contract VERSION", () => {
    withTempDir((dir) => {
      const repo = join(dir, "repo");
      const firstSha = initReleaseFixtureRepo(repo);
      git(repo, ["tag", "-a", "v1.0.0", "-m", "Release v1.0.0", firstSha]);

      const pluginRoot = join(repo, "plugins/x");
      mkdirSync(join(pluginRoot, "dist"), { recursive: true });
      mkdirSync(join(pluginRoot, "fixtures"), { recursive: true });
      mkdirSync(join(pluginRoot, "tests"), { recursive: true });
      const manifestBytes = Buffer.from(
        `${JSON.stringify(
          {
            schema: 1,
            siteId: "x",
            name: "X",
            matches: [
              "https://x.com/*",
              "https://www.x.com/*",
              "https://mobile.x.com/*",
              "https://twitter.com/*",
            ],
            canonicalDomainAliases: { "twitter.com": "x.com" },
            reads: ["post text"],
          },
          null,
          2,
        )}\n`,
      );
      writeFileSync(join(pluginRoot, "plugin.json"), manifestBytes);
      writeFileSync(
        join(pluginRoot, "dist/index.js"),
        'import { CONTRACT_VERSION } from "@unpolar/sites-contract";\nexport const siteVersion = CONTRACT_VERSION;\n',
      );
      writeFileSync(join(pluginRoot, "dist/index.d.ts"), "export declare const siteVersion: 1;\n");
      writeFileSync(join(pluginRoot, "fixtures/synthetic.html"), "<article>Synthetic</article>\n");
      writeFileSync(
        join(pluginRoot, "tests/x.test.ts"),
        'import { it } from "vitest";\nit("@task-045 @REQ-SITE-CHOICE x fixture", () => {});\n',
      );
      git(repo, ["add", "-A"]);
      git(repo, ["commit", "-q", "-m", "add plugin x"]);

      const outDir = join(dir, "out");
      const packRes = packRelease(repo, outDir);
      expect(packRes.status).toBe(0);
      expect(packRes.stdout).toContain("PACKED v1.1.0");

      const manifest = JSON.parse(
        readFileSync(join(outDir, "release.json"), "utf-8"),
      ) as ReleaseManifest;
      expect(manifest.tag).toBe("v1.1.0");
      expect(manifest.contract_version).toBe(1);
      expect(manifest.plugins).toEqual([
        {
          site_id: "x",
          manifest_path: "plugins/x/plugin.json",
          manifest_sha256: sha256Hex(manifestBytes),
        },
      ]);

      const tarList = spawnSync("tar", ["-tzf", join(outDir, "unpolar-sites-v1.1.0.tgz")], {
        encoding: "utf-8",
      });
      expect(tarList.status).toBe(0);
      expect(tarList.stdout).toContain("package/plugins/x/plugin.json");
      expect(tarList.stdout).toContain("package/plugins/x/dist/index.js");
      expect(tarList.stdout).not.toContain("fixtures/");
      expect(tarList.stdout).not.toContain("tests/");
    });
  });

  it("@task-036g B4 produces byte-identical tarball and release.json with req_tags and excludes devDependencies and fixtures", () => {
    withTempDir((dir) => {
      const repo = join(dir, "repo");
      initReleaseFixtureRepo(repo);

      const outA = join(dir, "pack-a");
      const outB = join(dir, "pack-b");
      for (const outDir of [outA, outB]) {
        expect(packRelease(repo, outDir).status).toBe(0);
      }

      const tgzA = readFileSync(join(outA, "unpolar-sites-v1.0.0.tgz"));
      const tgzB = readFileSync(join(outB, "unpolar-sites-v1.0.0.tgz"));
      const relA = readFileSync(join(outA, "release.json"));
      const relB = readFileSync(join(outB, "release.json"));
      const sumsA = readFileSync(join(outA, "SHA256SUMS"), "utf-8");
      const sumsB = readFileSync(join(outB, "SHA256SUMS"), "utf-8");

      expect(tgzA.equals(tgzB)).toBe(true);
      expect(relA.equals(relB)).toBe(true);
      expect(sumsA).toBe(sumsB);

      const manifest = JSON.parse(relA.toString("utf-8")) as ReleaseManifest;
      expect(manifest.tarball_sha256).toBe(sha256Hex(tgzA));
      expect(manifest.tarball_sri_sha512).toBe(sriSha512(tgzA));
      expect(manifest.req_tags).toEqual(["REQ-SITE-CHOICE"]);
      expect(sumsA).toContain(`${manifest.tarball_sha256}  unpolar-sites-v1.0.0.tgz`);

      const packedPkgRaw = spawnSync(
        "tar",
        ["-xOf", join(outA, "unpolar-sites-v1.0.0.tgz"), "package/package.json"],
        { encoding: "utf-8" },
      );
      expect(packedPkgRaw.status).toBe(0);
      const packedPkg = JSON.parse(packedPkgRaw.stdout) as Record<string, unknown>;
      expect(packedPkg["name"]).toBe("@unpolar/sites");
      expect(packedPkg["devDependencies"]).toBeUndefined();
      expect(packedPkg["dependencies"]).toBeUndefined();

      const tarList = spawnSync("tar", ["-tzf", join(outA, "unpolar-sites-v1.0.0.tgz")], {
        encoding: "utf-8",
      });
      expect(tarList.stdout).toContain("package/LICENSE");
      expect(tarList.stdout).toContain("package/NOTICE");
      expect(tarList.stdout).toContain("package/release.json");
      expect(tarList.stdout).toContain("package/packages/contract/dist/index.js");
      expect(tarList.stdout).not.toContain("tests/");
      expect(tarList.stdout).not.toContain("fixtures/");
    });
  });

  it("@task-036g B5 installs packed v1.0.0 tarball via pnpm --frozen-lockfile without Entire credentials and matches SHA256SUMS", async () => {
    await withTempDirAsync(async (dir) => {
      const repo = join(dir, "repo");
      initReleaseFixtureRepo(repo);

      const outDir = join(dir, "release");
      expect(packRelease(repo, outDir).status).toBe(0);

      const tgzBytes = readFileSync(join(outDir, "unpolar-sites-v1.0.0.tgz"));
      const checksumsBytes = readFileSync(join(outDir, "SHA256SUMS"));
      const manifest = JSON.parse(
        readFileSync(join(outDir, "release.json"), "utf-8"),
      ) as ReleaseManifest;
      expect(checksumsBytes.toString("utf-8")).toContain(
        `${sha256Hex(tgzBytes)}  unpolar-sites-v1.0.0.tgz`,
      );

      const server = createServer((req, res) => {
        if (req.url === "/v1.0.0/unpolar-sites-v1.0.0.tgz") {
          res.writeHead(200, { "content-type": "application/gzip" });
          res.end(tgzBytes);
          return;
        }
        if (req.url === "/v1.0.0/SHA256SUMS") {
          res.writeHead(200, { "content-type": "text/plain" });
          res.end(checksumsBytes);
          return;
        }
        res.writeHead(404);
        res.end("not found");
      });

      await new Promise<void>((resolveListen) => {
        server.listen(0, "127.0.0.1", () => {
          resolveListen();
        });
      });

      try {
        const addr = server.address() as AddressInfo;
        const baseUrl = `http://127.0.0.1:${String(addr.port)}`;
        const cleanEnv: NodeJS.ProcessEnv = {
          PATH: process.env["PATH"],
          HOME: join(dir, "clean-home"),
          XDG_CACHE_HOME: join(dir, "clean-cache"),
        };
        mkdirSync(cleanEnv["HOME"] ?? "", { recursive: true });
        mkdirSync(cleanEnv["XDG_CACHE_HOME"] ?? "", { recursive: true });

        const verifyRes = await runCommandAsync(
          "python3",
          [
            join(REPO_ROOT, "tools/sites"),
            "verify-published-release",
            "--manifest",
            join(outDir, "release.json"),
            "--base-url",
            baseUrl,
          ],
          { cwd: dir, env: cleanEnv },
        );
        expect(verifyRes.status, `${verifyRes.stdout}\n${verifyRes.stderr}`).toBe(0);
        expect(verifyRes.stdout).toContain("verify-published-release: PASS");
        expect(verifyRes.stdout).toContain(manifest.tarball_sri_sha512);
      } finally {
        await new Promise<void>((resolveClose) => {
          server.close(() => {
            resolveClose();
          });
        });
      }
    });
  }, 20_000);

  it("@task-036g A1 confirms zero consumer repository names in release pipeline scripts and release.json", () => {
    const releaseScript = readFileSync(join(REPO_ROOT, "tools/sites/release.py"), "utf-8");
    const releaseTagsScript = readFileSync(join(REPO_ROOT, "tools/sites/release_tags.py"), "utf-8");
    const ciYaml = readFileSync(join(REPO_ROOT, ".github/workflows/ci.yml"), "utf-8");
    const releaseJobIdx = ciYaml.indexOf("  release-publish:");
    expect(releaseJobIdx).toBeGreaterThan(-1);
    const releaseJobSection = ciYaml.slice(releaseJobIdx);

    const forbiddenPatterns: readonly RegExp[] = [
      /unpolar-inference/i,
      /unpolar-post-training/i,
      /unpolar-training/i,
      /unpolar-premium/i,
      /DecisionKit/i,
      /github\.com[/:]bajor\/unpolar(?![-a-z0-9])/i,
      /(?<![@/])\bunpolar\b(?!-sites)/i,
    ];

    withTempDir((dir) => {
      const repo = join(dir, "repo");
      initReleaseFixtureRepo(repo);
      const outDir = join(dir, "out");
      expect(packRelease(repo, outDir).status).toBe(0);
      const releaseJsonText = readFileSync(join(outDir, "release.json"), "utf-8");

      for (const [label, content] of [
        ["tools/sites/release.py", releaseScript],
        ["tools/sites/release_tags.py", releaseTagsScript],
        ["ci.yml release-publish", releaseJobSection],
        ["release.json", releaseJsonText],
      ] as const) {
        for (const pattern of forbiddenPatterns) {
          expect(
            content,
            `${label} matched forbidden consumer pattern ${String(pattern)}`,
          ).not.toMatch(pattern);
        }
      }
    });
  });

  it("@task-036g A2 refuses pre-existing release tag reuse, moved remote tags, and tags outside main", () => {
    withTempDir((dir) => {
      const bareOrigin = join(dir, "origin.git");
      const repo = join(dir, "repo");
      mkdirSync(bareOrigin);
      git(bareOrigin, ["init", "--bare", "-q", "-b", "main"]);

      const firstSha = initReleaseFixtureRepo(repo);
      git(repo, ["remote", "add", "origin", bareOrigin]);
      git(repo, ["push", "-q", "-u", "origin", "main"]);
      git(repo, ["tag", "-a", "v1.0.0", "-m", "Release v1.0.0", firstSha]);
      git(repo, ["push", "-q", "origin", "refs/tags/v1.0.0"]);

      const reuseRes = runSitesCli([
        "--root",
        repo,
        "check-contract-version",
        "--main-ref",
        "origin/main",
        "--verify-remote",
        "--candidate-tag",
        "v1.0.0",
      ]);
      expect(reuseRes.status).not.toBe(0);
      expect(reuseRes.stderr).toContain("already exists");

      git(repo, ["checkout", "-q", "-b", "side-branch"]);
      writeFileSync(join(repo, "README.md"), "# side branch\n");
      git(repo, ["add", "README.md"]);
      git(repo, ["commit", "-q", "-m", "side commit"]);
      const sideSha = git(repo, ["rev-parse", "HEAD"]);
      git(repo, ["tag", "-a", "v1.1.0", "-m", "Bad side tag", sideSha]);

      const sideTagRes = runSitesCli([
        "--root",
        repo,
        "check-contract-version",
        "--main-ref",
        "origin/main",
      ]);
      expect(sideTagRes.status).not.toBe(0);
      expect(sideTagRes.stderr).toContain("outside");

      git(repo, ["tag", "-d", "v1.1.0"]);
      git(repo, ["checkout", "-q", "main"]);
      writeFileSync(join(repo, "README.md"), "# moved tag target\n");
      git(repo, ["add", "README.md"]);
      git(repo, ["commit", "-q", "-m", "second main commit"]);
      const secondSha = git(repo, ["rev-parse", "HEAD"]);
      git(repo, ["push", "-q", "origin", "main"]);
      git(repo, ["tag", "-f", "v1.0.0", secondSha]);

      const movedRes = runSitesCli([
        "--root",
        repo,
        "check-contract-version",
        "--main-ref",
        "origin/main",
        "--verify-remote",
      ]);
      expect(movedRes.status).not.toBe(0);
      expect(movedRes.stderr).toContain("moved");
    });
  });
});
