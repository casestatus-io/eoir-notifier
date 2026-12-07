import type { OrganizationView, RunDetail, SchedulePage, SheetRunView, SheetsPage, SheetView } from "../api/gen";

const T0 = "2026-12-05T10:08:00Z";

export function makeRun(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    id: 7,
    status: "completed",
    trigger: "schedule",
    schedule_name: "daily",
    mode: "normal",
    refresh: false,
    cancel_requested: false,
    created_at: T0,
    started_at: T0,
    finished_at: "2026-12-05T12:29:00Z",
    duration_seconds: 8460,
    idle_seconds: 0,
    cases_done: 300,
    cases_total: 300,
    n_sheets: 3,
    n_done: 3,
    n_failed: 0,
    n_skipped: 0,
    n_cancelled: 0,
    n_changes: 4,
    n_errors: 0,
    emails_sent: 6,
    seconds_left: null,
    error_type: null,
    sheets: [],
    ...overrides,
  };
}

export function makeSheetRun(overrides: Partial<SheetRunView> = {}): SheetRunView {
  return {
    position: 0,
    spreadsheet_id: "key-a",
    label: "Lawyer A",
    organization_name: "Acme Legal Aid",
    state: "done",
    skip_reason: null,
    error_type: null,
    cases_total: 100,
    cases_done: 100,
    n_changes: 1,
    n_errors: 0,
    emails_sent: 2,
    started_at: T0,
    finished_at: "2026-12-05T10:15:00Z",
    duration_seconds: 420,
    seconds_left: null,
    attempts: [],
    ...overrides,
  };
}

export function makeSheet(overrides: Partial<SheetView> = {}): SheetView {
  return {
    spreadsheet_id: "key-a",
    label: "Lawyer A",
    enabled: true,
    case_count: 100,
    recipient_count: 2,
    counted_at: T0,
    count_error_type: null,
    ...overrides,
  };
}

export function makeOrganization(overrides: Partial<OrganizationView> = {}): OrganizationView {
  return {
    name: "Acme Legal Aid",
    case_limit: 500,
    recipient_limit: 10,
    cases: 100,
    recipients: 2,
    blocked: false,
    block_reason: null,
    sheets: [makeSheet()],
    ...overrides,
  };
}

export function makeSheetsPage(organizations: OrganizationView[]): SheetsPage {
  return { organizations, case_limit_grace: 10, counted_at: T0 };
}

export function makeSchedule(paused: boolean): SchedulePage {
  return {
    paused,
    timezone: "America/New_York",
    entries: [{ name: "daily", cron: "8 5 * * *", mode: "normal", next_run_at: "2026-12-06T10:08:00Z" }],
  };
}
