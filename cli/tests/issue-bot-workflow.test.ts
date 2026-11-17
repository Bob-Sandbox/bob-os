/**
 * The shell steps of the GitHub issue bot workflow (examples/github-issue-bot/workflow.yml), run
 * with bash -e, as GitHub runs them, against stub `bobos` and `gh` commands. Needs bash and jq.
 */
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { parse } from "yaml";

const WORKFLOW = resolve(import.meta.dirname, "..", "..", "examples", "github-issue-bot", "workflow.yml");
const steps: { name: string; run: string }[] = parse(readFileSync(WORKFLOW, "utf8")).jobs.implement.steps;
const hasJq = spawnSync("jq", ["--version"]).status === 0;

const BOBOS = `#!/usr/bin/env bash
echo "bobos $*" >> "$STUB_LOG"
case "$1 $2" in
  "deployments run") printf '%s' "$RUN_JSON"; exit "\${RUN_CODE:-0}" ;;
  "sessions result") printf '%s' "$RESULT_JSON"; exit "\${RESULT_CODE:-0}" ;;
esac
`;
const GH = `#!/usr/bin/env bash
echo "gh $*" >> "$STUB_LOG"
cp "\${@: -1}" "$RUNNER_TEMP/posted.md"
`;

/** Run one step's script in a job folder, with the env of the step and of the runner. */
function runStep(job: string, name: string, env: Record<string, string> = {}) {
  const script = steps.find((s) => s.name === name)?.run;
  if (!script) throw new Error(`No step ${name}`);
  const file = join(job, `${name.replace(/\W+/g, "-")}.sh`);
  writeFileSync(file, script);
  const r = spawnSync("bash", ["-e", file], {
    encoding: "utf8",
    env: {
      PATH: `${join(job, "bin")}:${process.env.PATH}`, HOME: job, RUNNER_TEMP: job, STUB_LOG: join(job, "log"),
      GITHUB_OUTPUT: join(job, "output"), GITHUB_SERVER_URL: "https://ghe.example.com", GITHUB_REPOSITORY: "acme/shop",
      GITHUB_RUN_ID: "42", RUN_JSON: "", RESULT_JSON: "", ...env,
    },
  });
  const read = (f: string) => (existsSync(join(job, f)) ? readFileSync(join(job, f), "utf8") : "");
  return {
    code: r.status,
    outputs: Object.fromEntries(read("output").split("\n").filter(Boolean).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)])),
    log: read("log").split("\n").filter(Boolean),
    comment: read("posted.md"),
  };
}

function newJob(): string {
  const job = mkdtempSync(join(tmpdir(), "bobos-bot-"));
  spawnSync("mkdir", [join(job, "bin")]);
  for (const [cmd, text] of [["bobos", BOBOS], ["gh", GH]]) {
    writeFileSync(join(job, "bin", cmd), text);
    chmodSync(join(job, "bin", cmd), 0o755);
  }
  return job;
}

const comment = (job: string, env: Record<string, string>) =>
  runStep(job, "Comment on the issue", { GH_TOKEN: "t", ISSUE_NUMBER: "7", JOB_STATUS: "success", ...env });

describe.skipIf(!hasJq)("the GitHub issue bot workflow", () => {
  it("passes the issue text only through a file, and keeps the exit code and the session of a failed start", () => {
    const job = newJob();
    const title = 'Fix "it" $(touch pwned) `id`';
    const run = { id: "drun_1", status: "starting", session_id: "sesn_abc123" };
    const r = runStep(job, "Start the run", {
      ISSUE_NUMBER: "7", ISSUE_TITLE: title, ISSUE_BODY: "Body", ISSUE_URL: "https://ghe.example.com/acme/shop/issues/7",
      RUN_JSON: JSON.stringify(run), RUN_CODE: "1",
    });
    expect(r.code).toBe(1);
    expect(r.outputs).toEqual({ code: "1", session: "sesn_abc123" });
    expect(JSON.parse(readFileSync(join(job, "issue.json"), "utf8")).issue.title).toBe(title);
    expect(existsSync(join(job, "pwned"))).toBe(false);
    expect(r.log[0]).toBe(`bobos deployments run implement-issue --input-file ${job}/issue.json --idempotency-key gh-acme/shop-42 --retry 30m --json`);
  });

  it("says that Bob OS did not confirm a start, with the exit code, when the start gave no session", () => {
    const job = newJob();
    const start = runStep(job, "Start the run", { ISSUE_NUMBER: "7", ISSUE_TITLE: "t", ISSUE_BODY: "b", ISSUE_URL: "u", RUN_CODE: "2" });
    expect([start.code, start.outputs]).toEqual([2, { code: "2", session: "" }]);
    const r = comment(job, { START_CODE: start.outputs.code, JOB_STATUS: "failure" });
    expect(r.code).toBe(0);
    expect(r.comment).toMatch(/^Bob OS did not confirm that Bob started \(the start ended with exit code 2\)\. Re-run this workflow: it sends the same key, so it gets the same run/);
    expect(r.comment).not.toMatch(/no session/);
    // No exit code at all (the step did not run), or one that is not a number: no code in the comment.
    expect(comment(newJob(), { START_CODE: "2; rm -rf /" }).comment).toMatch(/\(the start step gave no exit code\)/);
  });

  it("uses the session in run.json, also when the start failed, and interrupts it on cancel", () => {
    const job = newJob();
    writeFileSync(join(job, "run.json"), JSON.stringify({ session_id: "sesn_abc123", status: "started" }));
    const r = comment(job, { START_CODE: "1", JOB_STATUS: "cancelled" });
    expect(r.comment).toBe("The workflow was cancelled, and it interrupted Bob's session sesn_abc123.\n");
    expect(runStep(job, "Interrupt the session").log).toContain("bobos sessions interrupt sesn_abc123");
    // A session id that breaks the rule is not used.
    const bad = newJob();
    writeFileSync(join(bad, "run.json"), JSON.stringify({ session_id: "sesn_x; touch pwned" }));
    expect(runStep(bad, "Interrupt the session")).toMatchObject({ code: 0, log: [] });
    expect(comment(bad, { START_CODE: "0" }).comment).toMatch(/^Bob OS did not confirm/);
    // No run.json at all.
    expect(runStep(newJob(), "Interrupt the session")).toMatchObject({ code: 0, log: [] });
  });

  it("lists only the pull requests of this repository on its server, and says when the result could not be read", () => {
    const job = newJob();
    writeFileSync(join(job, "run.json"), JSON.stringify({ session_id: "sesn_abc123" }));
    const result = {
      pull_requests: [
        { url: "https://ghe.example.com/acme/shop/pull/5" },
        { url: "https://github.com/acme/shop/pull/6" },
        { url: "https://ghe.example.com/acme/shop/pull/7/files" },
        { url: "https://ghe.example.com/acme/shopping/pull/8" },
      ],
    };
    let r = comment(job, { START_CODE: "0", CODE: "0", RESULT_JSON: JSON.stringify(result) });
    expect(r.comment).toBe("Bob opened a pull request for this issue:\n- https://ghe.example.com/acme/shop/pull/5\n");
    r = comment(job, { START_CODE: "0", CODE: "0", RESULT_JSON: JSON.stringify({ pull_requests: [] }) });
    expect(r.comment).toBe("Bob finished session sesn_abc123, but opened no pull request.\n");
    // A failed result call is not "no pull request".
    r = comment(job, { START_CODE: "0", CODE: "0", RESULT_CODE: "2" });
    expect(r.code).toBe(0);
    expect(r.comment).toMatch(/^Bob finished session sesn_abc123, but the workflow could not read its result\./);
  });
});
