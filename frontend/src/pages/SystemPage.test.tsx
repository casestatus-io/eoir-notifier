import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import type { SystemInfo } from "../api/gen";
import { makeSchedule } from "../test/fixtures";
import { renderApp, stubApi } from "../test/render";
import { SystemPage } from "./SystemPage";

function makeSystem(paused: boolean): SystemInfo {
  return {
    commit: null,
    eoir_api_url: "http://eoir-api.test",
    mailgun_domain: "mg.example.com",
    n_enabled_sheets: 1,
    n_organizations: 1,
    n_sheets: 1,
    schedule: makeSchedule(paused),
    settings: { case_limit_grace: 10, default_recipient_limit: 10, lookup_concurrency: 1, run_retention_days: 90 },
    started_at: "2026-12-06T00:00:00Z",
    worker: { heartbeat_at: null, running: true },
  };
}

it.each([
  { paused: false, button: "Pause all schedules" },
  { paused: true, button: "Resume all schedules" },
])("$button", async ({ paused, button }) => {
  const seen = stubApi({
    "GET /api/system": makeSystem(paused),
    "GET /api/schedule": makeSchedule(paused),
    "PUT /api/schedule": makeSchedule(!paused),
  });
  renderApp(<SystemPage />);

  await userEvent.click(await screen.findByRole("button", { name: button }));

  const put = seen.find((r) => r.method === "PUT");
  expect(JSON.parse(put?.body ?? "")).toEqual({ paused: !paused });
});
