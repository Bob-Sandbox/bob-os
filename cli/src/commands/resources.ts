import chalk from "chalk";
import type { Command } from "commander";
import { enc } from "../lib/api.js";
import { act, clientOf } from "../lib/context.js";
import { ago, fields, print, printJson, table, wantsJson } from "../lib/output.js";
import { hiddenInput, readStdin } from "../lib/prompt.js";

const SECRET_NAME = /^[A-Z][A-Z0-9_]*$/;

function registerAgents(program: Command): void {
  const agents = program.command("agents").description("See and manage agents");

  agents
    .command("list")
    .description("List agents")
    .option("--all", "include archived agents")
    .action(
      act(async (opts: { all?: boolean }, cmd: Command) => {
        const res = await clientOf(cmd).get<{ agents: any[] }>("/v1/agents");
        if (wantsJson(cmd)) return printJson(res);
        const rows = (res.agents ?? []).filter((a) => opts.all || !a.archived);
        table(
          ["NAME", "VERSION", "DESCRIPTION", "UPDATED", ...(opts.all ? ["ARCHIVED"] : [])],
          rows.map((a) => [
            a.name ?? a.id,
            a.version,
            (a.description ?? "").slice(0, 60),
            ago(a.updated_at),
            ...(opts.all ? [a.archived ? "yes" : ""] : []),
          ]),
        );
      }),
    );

  agents
    .command("get <id>")
    .description("Show an agent and its compiled definition")
    .option("--version <n>", "a specific version")
    .action(
      act(async (id: string, opts: { version?: string }, cmd: Command) => {
        const a = await clientOf(cmd).get<any>(`/v1/agents/${enc(id)}`, { version: opts.version });
        if (wantsJson(cmd)) return printJson(a);
        const d = a.definition ?? {};
        fields([
          ["name", a.name ?? a.id],
          ["version", a.version],
          ["description", d.description],
          ["groups", (d.groups ?? []).join(", ")],
          ["mode", d.mode],
          ["skills", (d.skills ?? []).join(", ")],
          ["subagents", (d.subagents ?? []).join(", ")],
          ["mcp servers", Object.keys(d.mcp_servers ?? {}).join(", ")],
          ["hooks", Object.keys(d.hooks ?? {}).join(", ")],
          ["approval", d.approval],
          ["max turns", d.max_turns],
          ["max cost", d.max_cost],
          ["secrets", (d.secrets ?? []).join(", ")],
          ["files", Object.keys(d.files ?? {}).join(", ")],
          ["created", a.created_at],
          ["updated", a.updated_at],
        ]);
        if (d.instructions) {
          print("");
          print(chalk.dim("instructions:"));
          print(d.instructions);
        }
      }),
    );

  agents
    .command("versions <id>")
    .description("List the versions of an agent")
    .action(
      act(async (id: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ versions: any[] }>(`/v1/agents/${enc(id)}/versions`);
        if (wantsJson(cmd)) return printJson(res);
        table(["VERSION", "CREATED"], (res.versions ?? []).map((v) => [v.version, v.created_at]));
      }),
    );

  agents
    .command("archive <id>")
    .description("Archive an agent; its sessions stay readable")
    .action(
      act(async (id: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).post<any>(`/v1/agents/${enc(id)}/archive`);
        if (wantsJson(cmd)) return printJson(res);
        print(`Archived agent ${id}.`);
      }),
    );
}

function registerEnvironments(program: Command): void {
  const envs = program.command("environments").alias("envs").description("See and manage environments");

  envs
    .command("list")
    .description("List environments")
    .action(
      act(async (_opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ environments: any[] }>("/v1/environments");
        if (wantsJson(cmd)) return printJson(res);
        table(
          ["NAME", "STATUS", "IMAGE", "DESCRIPTION"],
          (res.environments ?? [])
            .filter((e) => !e.archived)
            .map((e) => [e.name, e.status, e.image, (e.description ?? "").slice(0, 50)]),
        );
      }),
    );

  envs
    .command("get <name>")
    .description("Show an environment")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const e = await clientOf(cmd).get<any>(`/v1/environments/${enc(name)}`);
        if (wantsJson(cmd)) return printJson(e);
        fields([
          ["name", e.name],
          ["description", e.description],
          ["status", e.status],
          ["image", e.image],
          ["packages", e.packages],
          ["env", e.env ? Object.keys(e.env).join(", ") : undefined],
          ["secrets", (e.secrets ?? []).join(", ")],
          ["network", e.network],
          ["updated", e.updated_at],
        ]);
        if (e.status === "failed" && e.build_log) {
          print("");
          print(chalk.red("build log:"));
          print(e.build_log);
        }
      }),
    );

  envs
    .command("archive <name>")
    .description("Archive an environment")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).post<any>(`/v1/environments/${enc(name)}/archive`);
        if (wantsJson(cmd)) return printJson(res ?? { name, archived: true });
        print(`Archived environment ${name}.`);
      }),
    );
}

/** The secret value: from --from-env, from a hidden prompt, or from stdin. */
async function readSecretValue(name: string, fromEnv?: string): Promise<string> {
  if (fromEnv) {
    const v = process.env[fromEnv];
    if (v === undefined || v === "") {
      throw new Error(`The environment variable ${fromEnv} is not set or is empty.`);
    }
    return v;
  }
  if (process.stdin.isTTY) {
    return hiddenInput(`Value for ${name} (input is hidden): `);
  }
  // Piped: the whole of stdin, without the final line break.
  return (await readStdin()).replace(/\r?\n$/, "");
}

function registerSecrets(program: Command): void {
  const secrets = program.command("secrets").description("Manage the vault; a value can be set but not read back");

  secrets
    .command("set <name>")
    .description("Store a secret. The value comes from a hidden prompt, from stdin, or from --from-env")
    .option("--from-env <var>", "read the value from this environment variable")
    .action(
      act(async (name: string, opts: { fromEnv?: string }, cmd: Command) => {
        if (!SECRET_NAME.test(name)) {
          throw new Error(`Invalid secret name "${name}". Use capital letters, digits and _, starting with a letter.`);
        }
        const value = await readSecretValue(name, opts.fromEnv);
        if (value === "") throw new Error("The value is empty. Nothing was stored.");
        const res = await clientOf(cmd).put<any>(`/v1/secrets/${enc(name)}`, { value });
        if (wantsJson(cmd)) return printJson(res);
        print(`Stored secret ${name}.`);
      }),
    );

  secrets
    .command("list")
    .description("List secret names")
    .action(
      act(async (_opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ secrets: any[] }>("/v1/secrets");
        if (wantsJson(cmd)) return printJson(res);
        table(["NAME", "UPDATED"], (res.secrets ?? []).map((s) => [s.name, ago(s.updated_at)]));
      }),
    );

  secrets
    .command("delete <name>")
    .description("Delete a secret")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        await clientOf(cmd).delete(`/v1/secrets/${enc(name)}`);
        if (wantsJson(cmd)) return printJson({ name, deleted: true });
        print(`Deleted secret ${name}.`);
      }),
    );
}

export function registerResources(program: Command): void {
  registerAgents(program);
  registerEnvironments(program);
  registerSecrets(program);
}
