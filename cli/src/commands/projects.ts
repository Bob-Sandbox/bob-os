import { type Command, Option } from "commander";
import { ApiClient, enc } from "../lib/api.js";
import { act, clientOf, Exit, targetOf } from "../lib/context.js";
import { fmt, info, outputList, print, reportMutation, wantsJson, writeSuccess } from "../lib/output.js";
import { confirm } from "../lib/prompt.js";
import { getMe, nameFromUrl, useProject } from "./servers.js";

/** Go on with `--yes`, or after a yes in a terminal; without a terminal, `--yes` is needed. */
export async function confirmed(yes: boolean | undefined, question: string, refusal: string): Promise<void> {
  if (yes) return;
  if (!process.stdin.isTTY) throw new Error(`${refusal} Add --yes to confirm.`);
  if (!(await confirm(question))) throw new Exit(1);
}

function registerProjectsGroup(program: Command): void {
  const projects = program.command("projects").description("Manage the projects of the server (installation key)");

  projects
    .command("list")
    .description("List the projects")
    .action(
      act(async (_opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ projects: any[] }>("/v1/projects");
        await outputList(cmd, res, {
          rows: res.projects ?? [],
          columns: ["NAME", "MEMBERS", "DESCRIPTION", "CREATED", "ARCHIVED"],
          keys: ["name", "members", "description", "created_at", "archived"],
          hints: {
            name: { protected: true },
            description: { priority: 1 },
            created_at: { format: fmt.relativeTime },
            archived: { format: (v) => (v ? "yes" : "") },
          },
        });
      }),
    );

  projects
    .command("create <name>")
    .description("Create a project")
    .option("--description <text>", "what the project is for")
    .action(
      act(async (name: string, opts: { description?: string }, cmd: Command) => {
        const body: Record<string, unknown> = { name };
        if (opts.description !== undefined) body.description = opts.description;
        const res = await clientOf(cmd).post<any>("/v1/projects", body);
        reportMutation(cmd, res, `Created project ${name}. Work in it with \`bobos projects use ${name}\`.`);
      }),
    );

  projects
    .command("archive <name>")
    .description("Archive a project: its keys stop working, its data stays")
    .option("-y, --yes", "do not ask for confirmation")
    .action(
      act(async (name: string, opts: { yes?: boolean }, cmd: Command) => {
        await confirmed(opts.yes, `Archive the project "${name}"? Its keys stop working.`, `Archiving the project "${name}" stops its keys.`);
        const res = await clientOf(cmd).post<any>(`/v1/projects/${enc(name)}/archive`);
        reportMutation(cmd, res, `Archived project ${name}. Its data stays in the database.`);
      }),
    );

  projects
    .command("use <name>")
    .description("Work in a project: store it on the current server")
    .action(act(async (name: string, _opts, cmd: Command) => useProject(cmd, name)));
}

function registerKeys(program: Command): void {
  const keys = program.command("keys").description("Manage the keys of the project: one key for each member (admin)");

  keys
    .command("list")
    .description("List the keys of the project")
    .action(
      act(async (_opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ keys: any[] }>("/v1/keys");
        await outputList(cmd, res, {
          rows: res.keys ?? [],
          columns: ["ID", "NAME", "ROLE", "PREFIX", "CREATED", "LAST USED", "REVOKED"],
          keys: ["id", "name", "role", "prefix", "created_at", "last_used_at", "revoked_at"],
          hints: {
            id: { protected: true },
            name: { protected: true },
            prefix: { priority: 2 },
            created_at: { format: fmt.relativeTime, priority: 1 },
            last_used_at: { format: fmt.relativeTime },
            revoked_at: { format: fmt.relativeTime },
          },
        });
      }),
    );

  keys
    .command("create <name>")
    .description("Create a key for a member. The token is shown once")
    .addOption(new Option("--role <role>", "the role of the member").choices(["admin", "member"]).default("member"))
    .action(
      act(async (name: string, opts: { role: string }, cmd: Command) => {
        const target = targetOf(cmd);
        const client = new ApiClient(target);
        const key = await client.post<any>("/v1/keys", { name, role: opts.role });
        // The one place where the CLI prints a token: the server returns it only here.
        if (wantsJson(cmd)) return reportMutation(cmd, key, "");
        const project = target.project ?? (await getMe(client))?.project ?? "default";
        const base = target.name === "BOBOS_API_URL" ? nameFromUrl(target.url) : target.name;
        const suggested = project === "default" ? base : `${base}-${project}`;
        writeSuccess(`Created key ${key.id} for ${name} (${key.role}) in the project ${project}. The token is shown only this once:`);
        print(key.token);
        info("");
        info(`Give it to ${name}. They log in with:`);
        info(`  bobos login ${target.url} --name ${suggested} --token-stdin`);
      }),
    );

  keys
    .command("revoke <id>")
    .description("Revoke a key. It stops working at once; its sessions and member secrets stay")
    .option("-y, --yes", "do not ask for confirmation")
    .action(
      act(async (id: string, opts: { yes?: boolean }, cmd: Command) => {
        await confirmed(opts.yes, `Revoke the key ${id}? It stops working at once.`, `Revoking the key ${id} stops it at once.`);
        await clientOf(cmd).delete(`/v1/keys/${enc(id)}`);
        reportMutation(cmd, { id, revoked: true }, `Revoked key ${id}. Its sessions and member secrets stay.`);
      }),
    );
}

export function registerProjects(program: Command): void {
  registerProjectsGroup(program);
  registerKeys(program);
}
