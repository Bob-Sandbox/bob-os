import type { ReactNode } from "react";
import { Badge, Select } from "../components/ui";
import { FormField, LinesField, NamePicks, NumberInput, Section, Segmented, YamlField } from "../components/form";
import type { AgentPayload, ApplyResult } from "../lib/api";
import {
  GROUPS, asList, asText, hasMode, limitOf, modeChoices, withKey, withLimit, type AgentField,
} from "../lib/agentForm";

export type AgentErrors = Partial<Record<AgentField, string>>;

/**
 * The agent as a form, in sections: the basics first, the rest folded unless it has a value
 * or an error. It edits the apply payload; keys it does not show pass through.
 */
export function AgentForm({ value, onChange, editing, errors, onInvalid, secretNames, onOpenFiles }: {
  value: AgentPayload;
  onChange: (p: AgentPayload) => void;
  editing: boolean;
  errors: AgentErrors;
  onInvalid: (field: AgentField, reason: string | undefined) => void;
  secretNames: string[];
  onOpenFiles: () => void;
}) {
  const m = value.manifest;
  const set = (key: string, v: unknown) => onChange({ ...value, manifest: withKey(m, key, v) });
  const groups = Array.isArray(m.groups) ? asList(m.groups) : undefined;
  const secrets = asList(m.secrets);
  const modes = modeChoices(value);
  const mode = asText(m.mode);
  const fileList = Object.keys(value.files).sort();
  const has = (...fields: AgentField[]) => fields.some((f) => errors[f]);
  const limitText = (key: string) => {
    const v = limitOf(m, key);
    return v === undefined ? "" : String(v);
  };

  const toggleGroup = (g: string) => {
    const on = groups ?? GROUPS.map((x) => x.id);
    const next = on.includes(g) ? on.filter((x) => x !== g) : GROUPS.map((x) => x.id).filter((x) => x === g || on.includes(x));
    set("groups", next);
  };

  return (
    <div className="agent-form">
      <Section title="Basics" error={has("name", "description", "instructions")} hint="The agent's name, what it is for, and how it works.">
        <FormField label="Agent name" error={errors.name}
          hint={editing ? "An agent cannot be renamed. A new name in agent.md makes a new agent." : "Lowercase letters, digits and dashes. It is the agent's id."}>
          <input value={asText(m.name)} onChange={(e) => set("name", e.target.value)} placeholder="Enter agent name" spellCheck={false} readOnly={editing} aria-invalid={!!errors.name} />
        </FormField>
        <FormField label="Description" optional error={errors.description}>
          <input value={asText(m.description)} onChange={(e) => set("description", e.target.value || undefined)} placeholder="What this agent does, in one sentence" />
        </FormField>
        <FormField label="Instructions" optional={hasMode(value)} error={errors.instructions}
          hint="Markdown. The agent's role, how it works, and what it reports. This is the body of agent.md.">
          <textarea className="instructions-text" rows={12} value={value.instructions} onChange={(e) => onChange({ ...value, instructions: e.target.value })}
            placeholder="You are a helpful assistant. Describe the agent's role and how it works here." aria-invalid={!!errors.instructions} />
        </FormField>
      </Section>

      <Section title="Tools and approval" error={has("groups", "approval", "mode")} hint="What Bob can do in a session, and who decides on a risky action."
        defaultOpen={!!groups || m.approval === "auto" || !!mode || has("groups", "approval", "mode")}
        summary={<>{groups ? `${groups.length} tool groups` : "All tool groups"} · approval {asText(m.approval) || "ask"}{mode ? ` · starts in ${mode}` : ""}</>}>
        <FormField label="Tool groups" group error={errors.groups} hint={groups ? <button type="button" className="link-btn" onClick={() => set("groups", undefined)}>Allow all groups</button> : "All groups are on. Turn one off to limit the agent."}>
          <div className="chip-toggles">
            {GROUPS.map((g) => {
              const on = !groups || groups.includes(g.id);
              return (
                <button key={g.id} type="button" role="checkbox" aria-checked={on} className={`chip-toggle${on ? " chip-toggle-on" : ""}`} title={g.hint} onClick={() => toggleGroup(g.id)}>
                  <span className="mono">{g.id}</span>
                </button>
              );
            })}
          </div>
        </FormField>
        <FormField label="Approval" group error={errors.approval}
          hint={asText(m.approval) === "auto" ? "Bob decides by its own rules. No person is asked." : "An approval request waits for a person to allow or deny it."}>
          <Segmented label="Approval" value={asText(m.approval) === "auto" ? "auto" : "ask"} onChange={(v) => set("approval", v)}
            options={[{ value: "ask", label: "Ask a person" }, { value: "auto", label: "Bob decides" }]} />
        </FormField>
        <FormField label="Start mode" optional error={errors.mode} hint="The Bob mode the session starts in. With a start mode, the instructions can be empty.">
          <Select aria-label="Start mode" value={mode} onChange={(v) => set("mode", v || undefined)}
            options={[{ value: "", label: "The agent's own mode" }, ...[...modes, ...(mode && !modes.includes(mode) ? [mode] : [])].map((s) => ({ value: s, label: s }))]} />
        </FormField>
      </Section>

      <Section title="Limits" error={has("max_turns", "max_cost", "limits")} optional hint="Stop a session that runs too long or costs too much."
        defaultOpen={m.limits !== undefined || has("max_turns", "max_cost", "limits")}
        summary={m.limits ? [limitText("max_turns") && `${limitText("max_turns")} turns`, limitText("max_cost") && `${limitText("max_cost")} Bobcoins`].filter(Boolean).join(" · ") : "None"}>
        <div className="field-pair">
          <FormField label="Max turns" optional error={errors.max_turns ?? errors.limits} hint="Model requests in the session.">
            <NumberInput value={limitOf(m, "max_turns")} onChange={(v) => onChange({ ...value, manifest: withLimit(m, "max_turns", v) })} placeholder="No limit" />
          </FormField>
          <FormField label="Max cost" optional error={errors.max_cost} hint="Bobcoins for the session.">
            <NumberInput decimal value={limitOf(m, "max_cost")} onChange={(v) => onChange({ ...value, manifest: withLimit(m, "max_cost", v) })} placeholder="No limit" />
          </FormField>
        </div>
      </Section>

      <Section title="Secrets" error={has("secrets")} optional hint="Vault secrets that the sandbox gets as environment variables."
        defaultOpen={secrets.length > 0 || has("secrets")} summary={secrets.length ? secrets.join(", ") : "None"}>
        <FormField label="Secret names" optional error={errors.secrets} hint="One name per line, such as GITHUB_TOKEN.">
          <LinesField value={secrets} onChange={(v) => set("secrets", v.length ? v : undefined)} placeholder={"GITHUB_TOKEN"} />
        </FormField>
        <NamePicks names={secretNames} chosen={secrets} onAdd={(n) => set("secrets", [...secrets, n])} label="In the vault:" />
      </Section>

      <Section title="MCP servers and hooks" error={has("mcp_servers", "hooks")} optional hint="Tools from MCP servers, and commands that run on Bob's events. Written as YAML, as in agent.md."
        defaultOpen={m.mcp_servers !== undefined || m.hooks !== undefined || has("mcp_servers", "hooks")}
        summary={[count(m.mcp_servers, "MCP server"), count(m.hooks, "hook event")].filter(Boolean).join(" · ") || "None"}>
        <FormField label="MCP servers" optional error={errors.mcp_servers} hint={<>Server name, then <code>url</code> (and <code>headers</code>) or <code>command</code> and <code>args</code>. <code>{"${NAME}"}</code> is replaced with a secret.</>}>
          <YamlField value={m.mcp_servers} onChange={(v) => set("mcp_servers", v)} onInvalid={(r) => onInvalid("mcp_servers", r)}
            placeholder={"github:\n  url: https://api.githubcopilot.com/mcp/\n  headers:\n    Authorization: Bearer ${GITHUB_TOKEN}"} />
        </FormField>
        <FormField label="Hooks" optional error={errors.hooks} hint={<>Event name, then a list of <code>matcher</code>, <code>command</code> and <code>timeout</code>.</>}>
          <YamlField value={m.hooks} onChange={(v) => set("hooks", v)} onInvalid={(r) => onInvalid("hooks", r)}
            placeholder={"PreToolUse:\n  - matcher: execute_command\n    command: ./hooks/check-command.sh"} />
        </FormField>
      </Section>

      <Section title="Files" error={has("files")} optional hint="Skills, subagents, rules, hook scripts and modes: the other files of the agent folder."
        defaultOpen={fileList.length > 0 || has("files")} summary={fileList.length ? `${fileList.length} files` : "None"}>
        {errors.files && <span className="field-hint error-text" role="alert">{errors.files}</span>}
        {fileList.length > 0 ? (
          <ul className="file-list mono">
            {fileList.map((f) => <li key={f}>{f}</li>)}
          </ul>
        ) : <div className="muted small">The agent has no other files.</div>}
        <div className="muted small">
          Add, change or remove files in <button type="button" className="link-btn" onClick={onOpenFiles}>the agent.md view</button>. A skill or subagent is used only when the header names it.
        </div>
      </Section>
    </div>
  );
}

function count(v: unknown, what: string): string {
  const n = v && typeof v === "object" ? Object.keys(v).length : 0;
  return n ? `${n} ${what}${n === 1 ? "" : "s"}` : "";
}

/** What the plan of the dry run says, in a sentence. */
export function planSentence(plan: ApplyResult, editing: boolean): ReactNode {
  const id = <span className="mono">{plan.id}</span>;
  if (plan.action === "unchanged") return <>Nothing changes: {id} version {plan.version} has these settings.</>;
  if (plan.action === "create") return <>{editing ? "Save" : "Create"} makes the agent {id}, version {plan.version}.</>;
  return editing
    ? <>Save stores version {plan.version} of {id}.</>
    : <>An agent named {id} already exists. Create stores version {plan.version} of it.</>;
}

/** The live summary beside the form: what is filled in, and what the server says. */
export function AgentSummary({ value, plan, checking, problem, editing }: {
  value: AgentPayload; plan?: ApplyResult; checking: boolean; problem?: ReactNode; editing: boolean;
}) {
  const m = value.manifest;
  const name = asText(m.name);
  const groups = Array.isArray(m.groups) ? asList(m.groups) : undefined;
  const skills = asList(m.skills).map((s) => s.replace(/\/SKILL\.md$/, "").split("/").pop()!);
  const subagents = asList(m.subagents).map((s) => s.split("/").pop()!.replace(/\.md$/, ""));
  const none = (what: string) => <span className="muted">No {what} given yet</span>;
  const rows: [string, ReactNode][] = [
    ["Name", name ? <span className="mono">{name}</span> : none("name")],
    ["Description", asText(m.description) || none("description")],
    ["Instructions", value.instructions.trim() ? <span className="summary-clip">{value.instructions.trim().split("\n")[0]}</span> : hasMode(value) ? <span className="muted">The start mode's own</span> : none("instructions")],
    ["Tool groups", groups ? (groups.length ? <span className="chips">{groups.map((g) => <Badge key={g}>{g}</Badge>)}</span> : <span className="muted">None</span>) : "All"],
    ["Approval", asText(m.approval) === "auto" ? "Bob decides" : "Ask a person"],
  ];
  if (asText(m.mode)) rows.push(["Start mode", <span className="mono">{asText(m.mode)}</span>]);
  const turns = limitOf(m, "max_turns"), cost = limitOf(m, "max_cost");
  if (turns !== undefined || cost !== undefined) rows.push(["Limits", [turns !== undefined && `${turns} turns`, cost !== undefined && `${cost} Bobcoins`].filter(Boolean).join(", ")]);
  if (asList(m.secrets).length) rows.push(["Secrets", <span className="mono">{asList(m.secrets).join(", ")}</span>]);
  if (m.mcp_servers && typeof m.mcp_servers === "object") rows.push(["MCP servers", <span className="mono">{Object.keys(m.mcp_servers).join(", ")}</span>]);
  if (m.hooks && typeof m.hooks === "object") rows.push(["Hooks", <span className="mono">{Object.keys(m.hooks).join(", ")}</span>]);
  if (skills.length) rows.push(["Skills", <span className="mono">{skills.join(", ")}</span>]);
  if (subagents.length) rows.push(["Subagents", <span className="mono">{subagents.join(", ")}</span>]);
  const files = Object.keys(value.files).length;
  if (files) rows.push(["Files", `${files}`]);

  return (
    <aside className="summary-card" aria-label="Summary">
      <div className="summary-title">{name ? <span className="mono">{name}</span> : <span className="muted">Name of agent</span>}</div>
      <div className="summary-status" aria-live="polite">
        {problem ? <span className="error-text">{problem}</span>
          : checking ? <span className="muted">Checking with the server…</span>
          : plan ? (
            <>
              <div>{planSentence(plan, editing)}</div>
              {plan.action === "update" && plan.changes.length > 0 && <div className="muted small">Changes: {plan.changes.join(", ")}</div>}
              {plan.warnings.map((w) => <div key={w} className="warning-text small">{w}</div>)}
            </>
          ) : <span className="muted">{name ? "Fill in the form to check it." : "Give the agent a name to check it with the server."}</span>}
      </div>
      <dl className="summary-rows">
        {rows.map(([k, v]) => (
          <div key={k} className="summary-row"><dt>{k}</dt><dd>{v}</dd></div>
        ))}
      </dl>
    </aside>
  );
}
