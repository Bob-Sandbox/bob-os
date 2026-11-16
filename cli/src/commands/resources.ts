import chalk from "chalk";
import type { Command } from "commander";
import { enc } from "../lib/api.js";
import { act, clientOf } from "../lib/context.js";
import { envStatusText, fmt, getOutputFormat, outputDetail, outputList, print, reportMutation } from "../lib/output.js";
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
        const rows = (res.agents ?? []).filter((a) => opts.all || !a.archived);
        await outputList(cmd, res, {
          rows: res.agents ?? [],
          columns: ["NAME", "VERSION", "DESCRIPTION", "UPDATED", ...(opts.all ? ["ARCHIVED"] : [])],
          keys: ["name", "version", "description", "updated_at", ...(opts.all ? ["archived"] : [])],
          hints: {
            name: { protected: true },
            description: { priority: 1 },
            updated_at: { format: fmt.relativeTime },
            archived: { format: (v) => (v ? "yes" : "") },
          },
          display: rows.map((a) => ({ ...a, name: a.name ?? a.id })),
        });
      }),
    );

  agents
    .command("get <id>")
    .description("Show an agent and its compiled definition")
    .option("--version <n>", "a specific version")
    .action(
      act(async (id: string, opts: { version?: string }, cmd: Command) => {
        const a = await clientOf(cmd).get<any>(`/v1/agents/${enc(id)}`, { version: opts.version });
        const d = a.definition ?? {};
        outputDetail(cmd, a, {
          labels: ["Name", "Version", "Description", "Groups", "Mode", "Skills", "Subagents", "MCP servers", "Hooks",
            "Approval", "Max turns", "Max cost", "Secrets", "Files", "Archived", "Created", "Updated"],
          keys: ["name", "version", "description", "groups", "mode", "skills", "subagents", "mcp", "hooks",
            "approval", "max_turns", "max_cost", "secrets", "files", "archived", "created", "updated"],
          display: {
            name: a.name ?? a.id,
            version: a.version,
            description: d.description,
            groups: (d.groups ?? []).join(", "),
            mode: d.mode,
            skills: (d.skills ?? []).join(", "),
            subagents: (d.subagents ?? []).join(", "),
            mcp: Object.keys(d.mcp_servers ?? {}).join(", "),
            hooks: Object.keys(d.hooks ?? {}).join(", "),
            approval: d.approval,
            max_turns: d.max_turns,
            max_cost: d.max_cost,
            secrets: (d.secrets ?? []).join(", "),
            files: Object.keys(d.files ?? {}).join(", "),
            archived: a.archived ? "yes" : "no",
            created: a.created_at,
            updated: a.updated_at,
          },
        });
        if (getOutputFormat(cmd) === "table" && d.instructions) {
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
        await outputList(cmd, res, {
          rows: res.versions ?? [],
          columns: ["VERSION", "CREATED"],
          keys: ["version", "created_at"],
          hints: { version: { protected: true }, created_at: { format: fmt.relativeTime } },
        });
      }),
    );

  agents
    .command("archive <id>")
    .description("Archive an agent; its sessions stay readable")
    .action(
      act(async (id: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).post<any>(`/v1/agents/${enc(id)}/archive`);
        reportMutation(cmd, res, `Archived agent ${id}.`);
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
        await outputList(cmd, res, {
          rows: res.environments ?? [],
          columns: ["NAME", "STATUS", "IMAGE", "DESCRIPTION"],
          keys: ["name", "status", "image", "description"],
          hints: {
            name: { protected: true },
            status: { format: (v) => envStatusText(String(v ?? "")) },
            image: { overflow: "truncate-middle", priority: 2 },
            description: { priority: 1 },
          },
          display: (res.environments ?? []).filter((e) => !e.archived),
        });
      }),
    );

  envs
    .command("get <name>")
    .description("Show an environment")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const e = await clientOf(cmd).get<any>(`/v1/environments/${enc(name)}`);
        outputDetail(cmd, e, {
          labels: ["Name", "Description", "Status", "Image", "Packages", "Env", "Secrets", "Network", "Updated"],
          keys: ["name", "description", "status", "image", "packages", "env", "secrets", "network", "updated_at"],
          display: { ...e, status: envStatusText(e.status ?? ""), env: e.env ? Object.keys(e.env).join(", ") : "", secrets: (e.secrets ?? []).join(", ") },
        });
        if (getOutputFormat(cmd) === "table" && e.status === "failed" && e.build_log) {
          print("");
          print(chalk.red("build log:"));
          print(e.build_log);
        }
      }),
    );

  envs
    .command("rebuild <name>")
    .description("Build the image of an environment again")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).post<any>(`/v1/environments/${enc(name)}/rebuild`);
        reportMutation(cmd, res ?? { name }, `Rebuilding environment ${name}${res?.status ? ` (${res.status})` : ""}. Check it with \`bobos environments get ${name}\`.`);
      }),
    );

  envs
    .command("archive <name>")
    .description("Archive an environment")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).post<any>(`/v1/environments/${enc(name)}/archive`);
        reportMutation(cmd, res ?? { name, archived: true }, `Archived environment ${name}.`);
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

/** Member secrets (`--mine`) are under `/v1/me/secrets`, project secrets under `/v1/secrets`. */
const secretsPath = (mine?: boolean) => (mine ? "/v1/me/secrets" : "/v1/secrets");
const MINE = "your own member secret, which only your sessions use";

function registerSecrets(program: Command): void {
  const secrets = program.command("secrets").description("Manage the vault; a value can be set but not read back");

  secrets
    .command("set <name>")
    .description("Store a secret. The value comes from a hidden prompt, from stdin, or from --from-env")
    .option("--from-env <var>", "read the value from this environment variable")
    .option("--mine", MINE)
    .action(
      act(async (name: string, opts: { fromEnv?: string; mine?: boolean }, cmd: Command) => {
        if (!SECRET_NAME.test(name)) {
          throw new Error(`Invalid secret name "${name}". Use capital letters, digits and _, starting with a letter.`);
        }
        const value = await readSecretValue(name, opts.fromEnv);
        if (value === "") throw new Error("The value is empty. Nothing was stored.");
        const res = await clientOf(cmd).put<any>(`${secretsPath(opts.mine)}/${enc(name)}`, { value });
        reportMutation(cmd, res, `Stored ${opts.mine ? "your secret" : "secret"} ${name}.`);
      }),
    );

  secrets
    .command("list")
    .description("List secret names")
    .option("--mine", "list your own member secrets")
    .action(
      act(async (opts: { mine?: boolean }, cmd: Command) => {
        const res = await clientOf(cmd).get<{ secrets: any[] }>(secretsPath(opts.mine));
        await outputList(cmd, res, {
          rows: res.secrets ?? [],
          columns: ["NAME", "UPDATED"],
          keys: ["name", "updated_at"],
          hints: { name: { protected: true }, updated_at: { format: fmt.relativeTime } },
        });
      }),
    );

  secrets
    .command("delete <name>")
    .description("Delete a secret")
    .option("--mine", MINE)
    .action(
      act(async (name: string, opts: { mine?: boolean }, cmd: Command) => {
        await clientOf(cmd).delete(`${secretsPath(opts.mine)}/${enc(name)}`);
        reportMutation(cmd, { name, deleted: true }, `Deleted ${opts.mine ? "your secret" : "secret"} ${name}.`);
      }),
    );
}

export function registerResources(program: Command): void {
  registerAgents(program);
  registerEnvironments(program);
  registerSecrets(program);
}
