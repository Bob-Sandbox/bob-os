/** Environment definitions as YAML, the same files that `bobos apply` reads. */

import YAML from "yaml";
import type { Environment } from "./api";
import { ManifestError } from "./manifest";

/** The definition of a stored environment, as the body of an apply. */
export function specFromEnvironment(env: Environment, defaultImage?: string): Record<string, unknown> {
  const spec: Record<string, unknown> = { name: env.name };
  if (env.description) spec.description = env.description;
  // The stored `image` is the image that sessions run; `base_image` is what the user chose,
  // or the server's sandbox image when the user chose nothing.
  if (env.base_image && defaultImage && env.base_image !== defaultImage) spec.image = env.base_image;
  const packages = Object.fromEntries(Object.entries(env.packages ?? {}).filter(([, v]) => v && v.length));
  if (Object.keys(packages).length) spec.packages = packages;
  if (env.env && Object.keys(env.env).length) spec.env = env.env;
  if (env.secrets?.length) spec.secrets = env.secrets;
  const network = env.network ?? { mode: "open" };
  spec.network = network.allow?.length ? { mode: network.mode, allow: network.allow } : { mode: network.mode };
  return spec;
}

export function environmentYaml(env: Environment, defaultImage?: string): string {
  return YAML.stringify(specFromEnvironment(env, defaultImage), { lineWidth: 0 });
}

export function parseEnvironmentYaml(text: string, requireName = true): Record<string, unknown> {
  let data: unknown;
  try {
    data = YAML.parse(text);
  } catch (err) {
    throw new ManifestError(`The YAML is not valid: ${(err as Error).message}`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new ManifestError("The YAML must be a mapping that describes one environment.");
  }
  const body = data as Record<string, unknown>;
  if (requireName && (typeof body.name !== "string" || !body.name)) throw new ManifestError('The environment needs a "name".');
  return body;
}

export const NEW_ENVIRONMENT = `# A sandbox: the base image plus packages, variables and network rules.
name: my-env
description: What this environment is for.

packages:
  apt: []
  pip: []
  npm: []

env: {}

network:
  mode: open
`;

// -- the environment form ------------------------------------------------------------

export const blankEnvironment = (): Record<string, unknown> => ({ name: "" });

/** The YAML text of a spec, for the File view. */
export const specYaml = (spec: Record<string, unknown>): string => YAML.stringify(spec, { lineWidth: 0 });

export type PackageKind = "apt" | "pip" | "npm";
export const PACKAGE_KINDS: { id: PackageKind; label: string; hint: string }[] = [
  { id: "apt", label: "apt", hint: "Debian packages" },
  { id: "pip", label: "pip", hint: "Python packages" },
  { id: "npm", label: "npm", hint: "Node packages, installed globally" },
];

const record = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});

/** The spec with `key` set, or without it when `value` is undefined or empty. Other keys keep their place. */
export function withSpecKey(spec: Record<string, unknown>, key: string, value: unknown): Record<string, unknown> {
  const empty = value === undefined || value === "" || (Array.isArray(value) && !value.length)
    || (typeof value === "object" && value !== null && !Array.isArray(value) && !Object.keys(value).length);
  if (empty) {
    const { [key]: _gone, ...rest } = spec;
    void _gone;
    return rest;
  }
  return { ...spec, [key]: value };
}

export const packagesOf = (spec: Record<string, unknown>, kind: PackageKind): string[] => {
  const v = record(spec.packages)[kind];
  return Array.isArray(v) ? v.map(String) : [];
};

export function withPackages(spec: Record<string, unknown>, kind: PackageKind, items: string[]): Record<string, unknown> {
  const packages = withSpecKey(record(spec.packages), kind, items);
  return withSpecKey(spec, "packages", packages);
}

export const networkOf = (spec: Record<string, unknown>): { mode: string; allow: string[] } => {
  const n = record(spec.network);
  return { mode: typeof n.mode === "string" ? n.mode : "open", allow: Array.isArray(n.allow) ? n.allow.map(String) : [] };
};

/** The spec with the network set. Open leaves out the allow list, which only restricted uses. */
export function withNetwork(spec: Record<string, unknown>, mode: string, allow: string[]): Record<string, unknown> {
  return { ...spec, network: mode === "restricted" && allow.length ? { mode, allow } : { mode } };
}

export const envOf = (spec: Record<string, unknown>): Record<string, string> =>
  Object.fromEntries(Object.entries(record(spec.env)).map(([k, v]) => [k, String(v)]));

export type EnvField =
  | "name" | "description" | "image" | "packages" | "packages.apt" | "packages.pip" | "packages.npm" | "env" | "secrets" | "network";

/** The server's messages (environments.py) start with the key they are about. */
const ENV_FIELDS: [RegExp, EnvField][] = [
  [/^name\b/, "name"],
  [/^description\b/, "description"],
  [/^image\b|^The default environment always/, "image"],
  [/^packages\.apt\b|'packages\.apt'/, "packages.apt"],
  [/^packages\.pip\b|'packages\.pip'/, "packages.pip"],
  [/^packages\.npm\b|'packages\.npm'/, "packages.npm"],
  [/^packages\b|^unknown environment key: 'packages\./, "packages"],
  [/^env\b/, "env"],
  [/^secrets\b/, "secrets"],
  [/^network\b|^unknown environment key: 'network\./, "network"],
];

/** The field a server message is about, or undefined when the form has no field for it. */
export function envFieldOf(message: string): EnvField | undefined {
  return ENV_FIELDS.find(([re]) => re.test(message))?.[1];
}

const ENV_NAME = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
const SECRET = /^[A-Z][A-Z0-9_]*$/;
const VAR = /^[A-Za-z_][A-Za-z0-9_]*$/;

export const validEnvName = (spec: Record<string, unknown>) => typeof spec.name === "string" && ENV_NAME.test(spec.name);

/** The checks the form makes before it asks the server: the server makes them again. */
export function environmentChecks(spec: Record<string, unknown>): Partial<Record<EnvField, string>> {
  const out: Partial<Record<EnvField, string>> = {};
  const name = typeof spec.name === "string" ? spec.name.trim() : "";
  if (name && !ENV_NAME.test(name)) out.name = "Use 1 to 63 lowercase letters, digits and dashes. Start and end with a letter or a digit.";
  const badVar = Object.keys(envOf(spec)).find((k) => !VAR.test(k));
  if (badVar) out.env = `${badVar} is not a variable name: use letters, digits and _, and do not start with a digit.`;
  const secrets = Array.isArray(spec.secrets) ? spec.secrets.map(String) : [];
  const bad = secrets.find((s) => !SECRET.test(s));
  if (bad) out.secrets = `${bad} is not a secret name: use capital letters, digits and _, and start with a letter.`;
  return out;
}
