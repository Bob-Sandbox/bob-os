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

export function parseEnvironmentYaml(text: string): Record<string, unknown> {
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
  if (typeof body.name !== "string" || !body.name) throw new ManifestError('The environment needs a "name".');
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
