import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { REPOSITORY_ROOT, SCHEMA_NAMES, createValidator } from "../src/index.ts";

const ATHLETE = "0b6f2a8e-4c1d-4f4e-9a52-3f7b1d2c9e10";
const WORKOUT = "7d0c5c3e-2b8a-4f61-8c2e-1a9b6e4d3f21";

function validRecommendation(): Record<string, unknown> {
  return {
    schemaVersion: "1.0",
    recommendationType: "modify_workout",
    athleteId: ATHLETE,
    subject: { type: "workout", id: WORKOUT, expectedVersion: 2 },
    summary: "Shorten today's easy ride to fit the available time.",
    reasonCodes: ["SCHEDULE_TIME_REDUCED", "PURPOSE_AEROBIC_PRESERVED"],
    evidenceRefs: [`workout:${WORKOUT}`],
    changes: [{ op: "replace", path: "/durationSeconds", value: 2700 }],
    uncertainties: [],
    requiresConfirmation: true,
  };
}

describe("authoritative schemas", () => {
  it.each(SCHEMA_NAMES)("%s compiles under strict Ajv 2020-12", (name) => {
    expect(() => createValidator(name)).not.toThrow();
  });
});

describe("workout examples (synthetic)", () => {
  const validate = createValidator("workout");
  const dir = new URL("examples/workouts/", REPOSITORY_ROOT);
  const files = readdirSync(dir).filter((f) => f.endsWith(".json"));

  it("has at least one example to check", () => {
    expect(files.length).toBeGreaterThan(0);
  });

  it.each(files)("%s validates", (file) => {
    const doc: unknown = JSON.parse(readFileSync(new URL(file, dir), "utf8"));
    const ok = validate(doc);
    expect(validate.errors ?? []).toEqual([]);
    expect(ok).toBe(true);
  });
});

describe("content workout library", () => {
  const validate = createValidator("workout");
  const library = JSON.parse(
    readFileSync(new URL("content/workouts/library.json", REPOSITORY_ROOT), "utf8"),
  ) as { workouts: Array<{ id: string }> };

  it("has templates", () => {
    expect(library.workouts.length).toBeGreaterThan(10);
  });

  it.each(library.workouts.map((w) => [w.id, w] as const))("%s validates", (_id, doc) => {
    const ok = validate(doc);
    expect(validate.errors ?? []).toEqual([]);
    expect(ok).toBe(true);
  });
});

describe("recommendation schema", () => {
  const validate = createValidator("recommendation");

  it("accepts a well-formed draft", () => {
    expect(validate(validRecommendation())).toBe(true);
  });

  it("rejects changes to paths outside the allowlist (e.g. consent)", () => {
    const draft = validRecommendation();
    draft.changes = [{ op: "replace", path: "/consent/ai", value: true }];
    expect(validate(draft)).toBe(false);
  });

  it("requires at least one reason code", () => {
    const draft = validRecommendation();
    draft.reasonCodes = [];
    expect(validate(draft)).toBe(false);
  });

  it("rejects undeclared properties", () => {
    expect(validate({ ...validRecommendation(), applyImmediately: true })).toBe(false);
  });

  it("rejects evidence refs outside known namespaces", () => {
    const draft = validRecommendation();
    draft.evidenceRefs = ["https://evil.example/exfil"];
    expect(validate(draft)).toBe(false);
  });

  it("rejects a non-uuid athlete id", () => {
    expect(validate({ ...validRecommendation(), athleteId: "athlete-b" })).toBe(false);
  });
});
