/**
 * Cross-language contracts.
 *
 * The JSON Schemas in the repository-root `schemas/` directory are authoritative
 * (AGENTS.md conflict order: machine schema outranks prose). This package loads them
 * from that single location rather than copying them, and exposes strict validators.
 */
import { readFileSync } from "node:fs";
import { Ajv2020, type ValidateFunction } from "ajv/dist/2020.js";
import addFormatsModule from "ajv-formats";

export const SCHEMA_NAMES = ["recommendation", "workout"] as const;
export type SchemaName = (typeof SCHEMA_NAMES)[number];

const SCHEMA_DIR = new URL("../../../schemas/", import.meta.url);
export const REPOSITORY_ROOT = new URL("../../../", import.meta.url);

export function loadSchema(name: SchemaName): Record<string, unknown> {
  const raw = readFileSync(new URL(`${name}.schema.json`, SCHEMA_DIR), "utf8");
  return JSON.parse(raw) as Record<string, unknown>;
}

// ajv-formats ships CJS; under NodeNext its default export may be nested.
const addFormats = ("default" in addFormatsModule
  ? addFormatsModule.default
  : addFormatsModule) as unknown as (ajv: Ajv2020) => Ajv2020;

/** Strict mode: unknown keywords or ambiguous schemas are errors, not silently ignored. */
export function createValidator(name: SchemaName): ValidateFunction {
  const ajv = new Ajv2020({ strict: true, allErrors: true });
  addFormats(ajv);
  return ajv.compile(loadSchema(name));
}
