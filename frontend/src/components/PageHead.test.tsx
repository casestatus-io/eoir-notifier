import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { makeSchedule } from "../test/fixtures";
import { renderApp, stubApi } from "../test/render";
import { PageHead } from "./PageHead";

it("shows the paused banner and resumes the schedule", async () => {
  const seen = stubApi({
    "GET /api/schedule": makeSchedule(true),
    "PUT /api/schedule": makeSchedule(false),
  });
  renderApp(<PageHead>Sheets</PageHead>);
  expect(await screen.findByText("Schedule paused.")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Resume" }));

  await waitFor(() => expect(screen.queryByText("Schedule paused.")).not.toBeInTheDocument());
  const put = seen.find((r) => r.method === "PUT");
  expect(JSON.parse(put?.body ?? "")).toEqual({ paused: false });
});

it("shows no banner while the schedule runs", async () => {
  const seen = stubApi({ "GET /api/schedule": makeSchedule(false) });
  renderApp(<PageHead>Sheets</PageHead>);
  await screen.findByText("Sheets");
  await waitFor(() => expect(seen.length).toBeGreaterThan(0));
  expect(screen.queryByText("Schedule paused.")).not.toBeInTheDocument();
});
