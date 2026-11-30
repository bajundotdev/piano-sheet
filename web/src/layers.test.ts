import { expect, it } from "vitest";

// What each folder may use besides itself (types aside). main.ts puts them together.
const MAY: Record<string, string[]> = { core: [], services: ["core"], score: ["core", "services"], views: ["core", "services", "score"] };

const files = import.meta.glob<string>("./*/*.ts", { query: "?raw", import: "default", eager: true });

it("imports point one way: views, score, services, core", () => {
  const wrong: string[] = [];
  for (const [path, text] of Object.entries(files)) {
    const folder = path.split("/")[1]!;
    if (path.endsWith(".test.ts")) continue;
    for (const [, from] of text.matchAll(/^import (?!type )[^;]*?from "\.\.\/([a-z]+)\//gm)) {
      if (!MAY[folder]?.includes(from!)) wrong.push(`${path} uses ${from}`);
    }
  }
  expect(Object.keys(files).length).toBeGreaterThan(25);
  expect(wrong).toEqual([]);
});
