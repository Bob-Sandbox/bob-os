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
  const projects = program.command("projects").description("Manage the projects of the server (admin)");

  projects
    .command("list")
    .description("List the projects; * marks the one this server works in (`projects use`)")
    .action(
      act(async (_opts, cmd: Command) => {
        const pinned = targetOf(cmd).project;
        const res = await clientOf(cmd).get<{ projects: any[] }>("/v1/projects");
        // The JSON output stays the raw /v1/projects; only the table gets the marker.
        const rows = res.projects ?? [];
        await outputList(cmd, res, {
          rows,
          display: rows.map((p) => ({ current: pinned !== undefined && p.name === pinned, ...p })),
          columns: ["", "NAME", "MEMBERS", "DESCRIPTION", "CREATED", "ARCHIVED"],
          keys: ["current", "name", "members", "description", "created_at", "archived"],
          hints: {
            current: { format: (v) => (v ? "*" : "") },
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
    .description("Create a key for a member of the project. The token is shown once")
    // A project key is always a member; the server refuses `--role admin` and names `bobos admins create`.
    .addOption(new Option("--role <role>").default("member").hideHelp())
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

function registerAdmins(program: Command): void {
  const admins = program.command("admins").description("Manage the admin keys of the server: an admin works in every project (admin)");

  admins
    .command("list")
    .description("List the admin keys")
    .action(
      act(async (_opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ admins: any[] }>("/v1/admins");
        await outputList(cmd, res, {
          rows: res.admins ?? [],
          columns: ["ID", "NAME", "PREFIX", "CREATED", "LAST USED", "REVOKED"],
          keys: ["id", "name", "prefix", "created_at", "last_used_at", "revoked_at"],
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

  admins
    .command("create <name>")
    .description("Create an admin key. The token is shown once")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const target = targetOf(cmd);
        const key = await new ApiClient(target).post<any>("/v1/admins", { name });
        // The one place where the CLI prints an admin token: the server returns it only here.
        if (wantsJson(cmd)) return reportMutation(cmd, key, "");
        const base = target.name === "BOBOS_API_URL" ? nameFromUrl(target.url) : target.name;
        writeSuccess(`Created admin key ${key.id} for ${name}. The token is shown only this once:`);
        print(key.token);
        info("");
        info(`Give it to ${name}. They log in with:`);
        info(`  bobos login ${target.url} --name ${base} --token-stdin`);
      }),
    );

  admins
    .command("revoke <id>")
    .description("Revoke an admin key. It stops working at once; its sessions and member secrets stay")
    .option("-y, --yes", "do not ask for confirmation")
    .action(
      act(async (id: string, opts: { yes?: boolean }, cmd: Command) => {
        await confirmed(opts.yes, `Revoke the admin key ${id}? It stops working at once.`, `Revoking the admin key ${id} stops it at once.`);
        await clientOf(cmd).delete(`/v1/admins/${enc(id)}`);
        reportMutation(cmd, { id, revoked: true }, `Revoked admin key ${id}. Its sessions and member secrets stay.`);
      }),
    );
}

export function registerProjects(program: Command): void {
  registerProjectsGroup(program);
  registerKeys(program);
  registerAdmins(program);
}
