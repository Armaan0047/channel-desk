import { chromium } from "@playwright/test";
import assert from "node:assert/strict";

const browser = await chromium.launch({ channel: "msedge", headless: true });
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("http://127.0.0.1:8765");
  await page.getByRole("heading", { name: "Channel overview" }).waitFor();
  const buttons = page.locator("aside .navgroup button");
  const titles = await buttons.evaluateAll((nodes) =>
    nodes.map((n) => n.title),
  );
  assert.equal(titles.length, 5);
  for (const title of titles) {
    await page
      .getByRole("button", { name: title, exact: true })
      .first()
      .click();
    await page
      .getByRole("heading", {
        name: title === "Overview" ? "Channel overview" : title,
        exact: true,
      })
      .waitFor();
  }
  const select = page.getByLabel("Active channel");
  const secondName = (
    await select.locator("option").nth(1).textContent()
  )?.trim();
  await select.selectOption("2");
  if (secondName) {
    await page
      .getByText(`${secondName.toUpperCase()} WORKSPACE`, { exact: true })
      .waitFor();
  }
  await page.getByLabel("Toggle theme").click();
  await page.getByLabel("Toggle sidebar").click();
  assert.deepEqual(errors, []);
  console.log(
    "5 simplified destinations, channel switch, theme and sidebar passed in Edge.",
  );
} finally {
  await browser.close();
}
