import { expect, test } from "vitest";
import { pageFromHash, pages } from "./navigation";

test("all five main destinations round trip", () => {
  expect(pages).toHaveLength(5);
  for (const p of pages)
    expect(pageFromHash("#" + encodeURIComponent(p))).toBe(p);
});

test("legacy routes map cleanly and unknown opens overview", () => {
  expect(pageFromHash("#AI%20Strategist")).toBe("Channels");
  expect(pageFromHash("#Automation%20Center")).toBe("Autopilot");
  expect(pageFromHash("#Video%20Library")).toBe("Videos");
  expect(pageFromHash("#unknown")).toBe("Overview");
});
