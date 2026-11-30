import { expect, it } from "vitest";

import { LAYOUTS } from "./layouts";

it("asks for the same pages at any zoom or width, unless the lines are broken anew", () => {
  for (const l of Object.values(LAYOUTS)) {
    const asked = new Set([[900, 40], [400, 40], [900, 80]].map(([w, z]) => JSON.stringify(l.request(w!, z!))));
    expect(asked.size).toBe(l.reflows ? 3 : 1);
  }
});

it("shows A4 at its size, or as wide as there is room", () => {
  expect(LAYOUTS.page.pageWidth(840, 1200, 40)).toBe(794);
  expect(LAYOUTS.page.pageWidth(840, 350, 40)).toBe(350);
  expect(LAYOUTS.page.pageWidth(840, 350, 80)).toBe(700);
});

it("shows the endless line as long as it is drawn", () => {
  expect(LAYOUTS.wide.pageWidth(14704, 350, 40)).toBe(14704);
  expect(LAYOUTS.wide.pageWidth(14704, 350, 60)).toBe(22056);
});

it("fits the endless page to the sheet", () => {
  expect(LAYOUTS.tall.request(800, 40)).toEqual({ width: 2000, scale: 40 });
  expect(LAYOUTS.tall.request(100, 40).width).toBe(700);
  expect(LAYOUTS.tall.pageWidth(1, 800, 60)).toBe(800);
});
