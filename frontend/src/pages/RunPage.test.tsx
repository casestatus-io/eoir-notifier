import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import type { RunDetail } from "../api/gen";
import { makeRun, makeSheetRun } from "../test/fixtures";
import { renderPath, stubApi } from "../test/render";

const failedA = makeSheetRun({ spreadsheet_id: "a", label: "Asylum docket", state: "failed", error_type: "APIError" });
const failedB = makeSheetRun({ spreadsheet_id: "b", label: "Detained", state: "failed", error_type: "WriteError" });
const done = makeSheetRun({ spreadsheet_id: "c", label: "Appeals" });

function show(run: RunDetail, active: RunDetail | null = null) {
  const seen = stubApi({
    "GET /api/runs/7": run,
    "GET /api/runs": { runs: [], active },
    "GET /api/schedule": { paused: false, timezone: "UTC", entries: [] },
    "POST /api/runs/7/cancel": { ...run, cancel_requested: true },
    "POST /api/runs/7/retry-failed": { ...run, status: "queued" },
    "POST /api/runs/7/sheets/a/retry": { ...run, status: "queued" },
  });
  renderPath("/runs/7");
  return seen;
}

it("offers Retry per failed sheet and Retry failed when more than one failed", async () => {
  const run = makeRun({ status: "failed", n_failed: 2, n_done: 1, sheets: [failedA, failedB, done] });
  const seen = show(run);

  expect(await screen.findByRole("button", { name: "Retry failed" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry Asylum docket" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry Detained" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
  const summary = screen.getByRole("region", { name: "Failures" });
  expect(within(summary).getByText("2 sheets failed")).toBeInTheDocument();
  expect(within(summary).getByText("Google Sheets error")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Retry Asylum docket" }));
  await waitFor(() => expect(seen.some((r) => r.path === "/api/runs/7/sheets/a/retry")).toBe(true));
});

it("shows no Retry failed for a single failure", async () => {
  show(makeRun({ status: "failed", n_failed: 1, sheets: [failedA, done] }));
  expect(await screen.findByRole("button", { name: "Retry Asylum docket" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry failed" })).not.toBeInTheDocument();
});

it("shows no error summary when nothing failed", async () => {
  show(makeRun({ sheets: [done] }));
  await screen.findByText("Appeals");
  expect(screen.queryByRole("region", { name: "Failures" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Retry/ })).not.toBeInTheDocument();
});

it("shows why a run failed before any sheet started", async () => {
  show(makeRun({ status: "failed", n_sheets: 0, n_done: 0, error_type: "TaskDied" }));
  const summary = await screen.findByRole("region", { name: "Failures" });
  expect(within(summary).getByText("The worker stopped")).toBeInTheDocument();
  expect(screen.queryByText("The run failed before any sheet started.")).not.toBeInTheDocument();
});

it("falls back to a generic sentence when a pre-sheet failure has no type", async () => {
  show(makeRun({ status: "failed", n_sheets: 0, n_done: 0 }));
  expect(await screen.findByText("The run failed before any sheet started.")).toBeInTheDocument();
});

it("offers Cancel only while active, and no retries", async () => {
  const run = makeRun({
    status: "running",
    finished_at: null,
    duration_seconds: null,
    n_failed: 2,
    sheets: [failedA, failedB, makeSheetRun({ spreadsheet_id: "d", state: "running", label: "Bond hearings" })],
  });
  const seen = show(run, run);
  expect(await screen.findByRole("button", { name: "Cancel" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Retry/ })).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  const confirm = within(await screen.findByRole("alertdialog", { name: "Cancel run?" }));
  expect(confirm.getByRole("button", { name: "Keep running" })).toBeInTheDocument();
  await userEvent.click(confirm.getByRole("button", { name: "Cancel run" }));
  await waitFor(() => expect(seen.some((r) => r.path === "/api/runs/7/cancel")).toBe(true));
});

it("shows Cancelling… instead of Cancel once a cancel is requested", async () => {
  const run = makeRun({ status: "running", cancel_requested: true, finished_at: null, duration_seconds: null });
  show(run, run);
  expect(await screen.findByText("Cancelling…")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
});

it("says so when the run doesn't exist", async () => {
  stubApi({
    "GET /api/runs/7": Response.json({ status_code: 404, detail: "Not found" }, { status: 404 }),
    "GET /api/runs": { runs: [], active: null },
  });
  renderPath("/runs/7");
  expect(await screen.findByText("Run not found.")).toBeInTheDocument();
});

it("shows percent done for a running run and its running sheet", async () => {
  const sheet = makeSheetRun({ label: "Detained", state: "running", cases_done: 45, cases_total: 219 });
  const run = makeRun({ status: "running", cases_done: 49, cases_total: 824, seconds_left: 3240, sheets: [sheet] });
  show(run, run);

  expect(await screen.findByText("5%")).toBeInTheDocument();
  expect(screen.getByText("49 of 824 cases")).toBeInTheDocument();
  expect(screen.getByText("~54m left")).toBeInTheDocument();
  expect(within(screen.getByRole("row", { name: /Detained/ })).getByText("20%")).toBeInTheDocument();
});

it("lists a retried sheet's earlier failures", async () => {
  const retried = makeSheetRun({ attempts: [{ error_type: "SendError", finished_at: "2026-12-05T10:15:00Z" }] });
  show(makeRun({ sheets: [retried] }));
  expect(await screen.findByText(/^Failed .+: Some emails failed to send$/)).toBeInTheDocument();
});
