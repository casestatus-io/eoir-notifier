import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { SheetsPage } from "../pages/SheetsPage";
import { makeOrganization, makeRun, makeSheet, makeSheetsPage } from "../test/fixtures";
import { renderApp, stubApi } from "../test/render";

const organizations = [
  makeOrganization({
    sheets: [
      makeSheet({ spreadsheet_id: "key-a", label: "Lawyer A" }),
      makeSheet({ spreadsheet_id: "key-b", label: "Lawyer B", enabled: false }),
      makeSheet({ spreadsheet_id: "key-c", label: "Intake", case_count: null, recipient_count: null, counted_at: null }),
    ],
  }),
];

function api(active: unknown = null) {
  return stubApi({
    "GET /api/sheets": makeSheetsPage(organizations),
    "GET /api/runs": { runs: [], active },
    "GET /api/schedule": { paused: false, timezone: "UTC", entries: [] },
    "POST /api/runs": makeRun({ id: 42, status: "queued", trigger: "manual" }),
  });
}

async function dialog() {
  return within(await screen.findByRole("dialog", { name: "New run" }));
}

it("opens Silent run on a disabled sheet with that sheet and Silent preselected", async () => {
  const seen = api();
  const onStarted = vi.fn();
  renderApp(<SheetsPage />, { onStarted });
  await userEvent.click(await screen.findByRole("button", { name: "Silent run Acme Legal Aid, Lawyer B" }));

  const form = await dialog();
  expect(form.getByLabelText("Sheets")).toHaveValue("key-b");
  expect(form.getByRole("radio", { name: /Silent/ })).toBeChecked();

  await userEvent.click(form.getByRole("checkbox", { name: "Bypass the EOIR API cache" }));
  await userEvent.click(form.getByRole("button", { name: "Start run" }));

  await waitFor(() => expect(onStarted).toHaveBeenCalled());
  const post = seen.find((r) => r.method === "POST");
  expect(JSON.parse(post?.body ?? "")).toEqual({ spreadsheet_id: "key-b", mode: "silent", refresh: true });
});

it("offers Silent run for an uncounted sheet", async () => {
  api();
  renderApp(<SheetsPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Silent run Acme Legal Aid, Intake" }));
  const form = await dialog();
  expect(form.getByLabelText("Sheets")).toHaveValue("key-c");
  expect(form.getByRole("radio", { name: /Silent/ })).toBeChecked();
});

it("opens Run… on an enabled sheet in Normal mode", async () => {
  const seen = api();
  renderApp(<SheetsPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Run Acme Legal Aid, Lawyer A" }));
  const form = await dialog();
  expect(form.getByRole("radio", { name: /Normal/ })).toBeChecked();
  await userEvent.click(form.getByRole("button", { name: "Start run" }));
  await waitFor(() => expect(seen.some((r) => r.method === "POST")).toBe(true));
  const post = seen.find((r) => r.method === "POST");
  expect(JSON.parse(post?.body ?? "")).toEqual({ spreadsheet_id: "key-a", mode: "normal", refresh: false });
});

it("disables starting a run while one is active", async () => {
  api(makeRun({ status: "running" }));
  renderApp(<SheetsPage />);
  const run = await screen.findByRole("button", { name: "Run Acme Legal Aid, Lawyer A" });
  await waitFor(() => expect(run).toBeDisabled());
  expect(run).toHaveAttribute("title", "A run is already active");
});
