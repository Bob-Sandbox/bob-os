import type { ReactNode } from "react";
import { FormField, KeyValueRows, LinesField, NamePicks, Section, Segmented } from "../components/form";
import type { EnvApplyResult } from "../lib/api";
import {
  PACKAGE_KINDS, envOf, networkOf, packagesOf, withNetwork, withPackages, withSpecKey, type EnvField,
} from "../lib/environment";

export type EnvErrors = Partial<Record<EnvField, string>>;

const text = (v: unknown) => (typeof v === "string" ? v : "");

/**
 * The environment as a form: each section has its title and help on the left and its fields on
 * the right. It edits the apply body; keys it does not show pass through.
 */
export function EnvironmentForm({ value, onChange, editing, errors, sandboxImage, secretNames }: {
  value: Record<string, unknown>;
  onChange: (spec: Record<string, unknown>) => void;
  editing: boolean;
  errors: EnvErrors;
  sandboxImage?: string;
  secretNames: string[];
}) {
  const set = (key: string, v: unknown) => onChange(withSpecKey(value, key, v));
  const net = networkOf(value);
  const pkgs = PACKAGE_KINDS.map((k) => ({ ...k, items: packagesOf(value, k.id) }));
  const pkgCount = pkgs.filter((p) => p.items.length).map((p) => `${p.items.length} ${p.label}`).join(", ");
  const vars = envOf(value);
  const secrets = Array.isArray(value.secrets) ? value.secrets.map(String) : [];
  const has = (...f: EnvField[]) => f.some((x) => errors[x]);

  return (
    <div className="env-form">
      <Section side title="General" error={has("name", "description")} hint="What the environment is for. Sessions name it to run in it.">
        <FormField label="Name" error={errors.name}
          hint={editing ? "An environment cannot be renamed." : "Lowercase letters, digits and dashes."}>
          <input value={text(value.name)} onChange={(e) => set("name", e.target.value)} placeholder="E.g. data-analysis" spellCheck={false} readOnly={editing} aria-invalid={!!errors.name} />
        </FormField>
        <FormField label="Description" optional error={errors.description}>
          <textarea rows={2} value={text(value.description)} onChange={(e) => set("description", e.target.value)} placeholder="What sessions in this environment are for" />
        </FormField>
      </Section>

      <Section side title="Networking" error={has("network")} hint="What the sandbox can reach over the network.">
        <FormField label="Outbound traffic" group error={net.mode === "restricted" ? undefined : errors.network}
          hint={net.mode === "restricted"
            ? "Only the hosts below, and Bob's own service hosts, on ports 80 and 443. DNS stays open."
            : "Every public address. Private networks, the server and other sandboxes are never reachable."}>
          <Segmented label="Outbound traffic" value={net.mode === "restricted" ? "restricted" : "open"} onChange={(m) => onChange(withNetwork(value, m, net.allow))}
            options={[{ value: "open", label: "Unrestricted" }, { value: "restricted", label: "Limited" }]} />
        </FormField>
        {net.mode === "restricted" && (
          <FormField label="Allowed hosts" optional error={errors.network} hint={<>Host names or public IPv4 CIDRs, one per line. <code>host:port</code> opens that one port instead of 80 and 443.</>}>
            <LinesField value={net.allow} onChange={(allow) => onChange(withNetwork(value, "restricted", allow))} rows={4} placeholder={"api.example.com\npypi.org\nfiles.pythonhosted.org"} />
          </FormField>
        )}
      </Section>

      <Section side title="Packages" error={has("packages", "packages.apt", "packages.pip", "packages.npm")} optional hint="Packages make the server build an image on top of the base image."
        defaultOpen={!!pkgCount || has("packages", "packages.apt", "packages.pip", "packages.npm")} summary={pkgCount || "None"}>
        {errors.packages && <span className="field-hint error-text" role="alert">{errors.packages}</span>}
        {pkgs.map((p) => (
          <FormField key={p.id} label={p.label} optional error={errors[`packages.${p.id}` as EnvField]} hint={`${p.hint}. Separate them with spaces or new lines; a version such as pytest==8.3.0 is allowed.`}>
            <LinesField words value={p.items} onChange={(items) => onChange(withPackages(value, p.id, items))} rows={2} aria-label={`${p.label} packages`} />
          </FormField>
        ))}
      </Section>

      <Section side title="Variables and secrets" error={has("env", "secrets")} optional hint="Environment variables of the sandbox, and vault secrets that it gets as variables."
        defaultOpen={Object.keys(vars).length > 0 || secrets.length > 0 || has("env", "secrets")}
        summary={[Object.keys(vars).length && `${Object.keys(vars).length} variables`, secrets.length && `${secrets.length} secrets`].filter(Boolean).join(", ") || "None"}>
        <FormField label="Variables" optional group error={errors.env} hint="Names must not start with BOBOS_ or LD_.">
          <KeyValueRows value={vars} onChange={(v) => set("env", v)} />
        </FormField>
        <FormField label="Secrets" optional error={errors.secrets} hint="Secret names, one per line, such as GITHUB_TOKEN.">
          <LinesField value={secrets} onChange={(v) => set("secrets", v)} placeholder="GITHUB_TOKEN" />
        </FormField>
        <NamePicks names={secretNames} chosen={secrets} onAdd={(n) => set("secrets", [...secrets, n])} label="In the vault:" />
      </Section>

      <Section side title="Base image" error={has("image")} optional hint="The image that sessions start from. It must contain Bob Shell and the Bob OS sandbox runner."
        defaultOpen={!!text(value.image) || has("image")} summary={text(value.image) ? <span className="mono">{text(value.image)}</span> : "The server's sandbox image"}>
        <FormField label="Image" optional error={errors.image} hint="Leave it empty to use the server's sandbox image. Build your own FROM that image.">
          <input className="mono" value={text(value.image)} onChange={(e) => set("image", e.target.value.trim())} placeholder={sandboxImage ?? "registry/name:tag"} spellCheck={false} />
        </FormField>
      </Section>
    </div>
  );
}

/** What the dry run says the apply does, in a sentence. */
export function envPlanSentence(plan: EnvApplyResult, editing: boolean): ReactNode {
  const name = <span className="mono">{plan.name}</span>;
  const build = plan.action !== "unchanged" && plan.status === "building" ? " The server then builds its image; sessions can use it when it is ready." : "";
  if (plan.action === "unchanged") return <>Nothing changes: {name} has these settings.</>;
  if (plan.action === "create") return <>{editing ? "Save" : "Create"} makes the environment {name}.{build}</>;
  return editing ? <>Save updates {name}.{build}</> : <>An environment named {name} already exists. Create updates it.{build}</>;
}
