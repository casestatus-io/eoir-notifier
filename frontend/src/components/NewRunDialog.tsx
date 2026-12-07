import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { createContext, type FormEvent, type ReactNode, useCallback, useContext, useState } from "react";
import type { Mode, RunDetail } from "../api/gen";
import { sheetsQuery, useRunBlocked, useStartRun } from "../api/queries";
import { Dialog } from "./Dialog";
import { MutationError } from "./MutationError";

type NewRunPreset = { spreadsheetId?: string | null; mode?: Mode };

const NewRunContext = createContext<(preset?: NewRunPreset) => void>(() => {});

/** Return a function that opens the New run dialog, optionally with a sheet and mode preselected. */
export function useNewRun() {
  return useContext(NewRunContext);
}

/** Render the button that opens the New run dialog. */
export function NewRunButton() {
  const blocked = useRunBlocked();
  const openNewRun = useNewRun();
  return (
    <button type="button" className="btn" {...blocked} onClick={() => openNewRun()}>
      <Plus className="icon" aria-hidden="true" />
      New run
    </button>
  );
}

const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "normal", label: "Normal", hint: "Email recipients and update the sheet." },
  { value: "dry_run", label: "Dry run", hint: "No email and no sheet update." },
  { value: "silent", label: "Silent", hint: "Update the sheet without emailing. Use this to baseline a new sheet." },
];

const ALL = "";

export function NewRunProvider({
  children,
  onStarted,
}: {
  children: ReactNode;
  onStarted: (run: RunDetail) => void;
}) {
  const [preset, setPreset] = useState<NewRunPreset | null>(null);
  const open = useCallback((next: NewRunPreset = {}) => setPreset(next), []);
  const close = useCallback(() => setPreset(null), []);
  return (
    <NewRunContext.Provider value={open}>
      {children}
      <Dialog open={preset !== null} onClose={close} title="New run">
        {preset && (
          <NewRunForm
            preset={preset}
            onCancel={close}
            onStarted={(run) => {
              close();
              onStarted(run);
            }}
          />
        )}
      </Dialog>
    </NewRunContext.Provider>
  );
}

function NewRunForm({
  preset,
  onCancel,
  onStarted,
}: {
  preset: NewRunPreset;
  onCancel: () => void;
  onStarted: (run: RunDetail) => void;
}) {
  const sheets = useQuery(sheetsQuery()).data;
  const start = useStartRun();
  const blocked = useRunBlocked(start.isPending);
  const [spreadsheetId, setSpreadsheetId] = useState(preset.spreadsheetId ?? ALL);
  const [mode, setMode] = useState<Mode>(preset.mode ?? "normal");
  const [refresh, setRefresh] = useState(false);
  const nEnabled = sheets?.organizations.flatMap((c) => c.sheets).filter((s) => s.enabled).length;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    start.mutate({ body: { spreadsheet_id: spreadsheetId || null, mode, refresh } }, { onSuccess: onStarted });
  };

  return (
    <form className="flow" data-space="large" onSubmit={submit}>
      <div className="field">
        <label htmlFor="new-run-sheet">Sheets</label>
        <select id="new-run-sheet" value={spreadsheetId} onChange={(e) => setSpreadsheetId(e.target.value)}>
          <option value={ALL}>All enabled sheets{nEnabled === undefined ? "" : ` (${nEnabled})`}</option>
          {sheets?.organizations.flatMap((c) =>
            c.sheets.map((s) => (
              <option key={s.spreadsheet_id} value={s.spreadsheet_id}>
                {c.name}, {s.label}
                {s.enabled ? "" : " (disabled)"}
              </option>
            )),
          )}
        </select>
      </div>
      <fieldset className="field">
        <legend>Mode</legend>
        <div className="flow" data-space="small">
          {MODES.map((m) => (
            <label key={m.value} className="option">
              <input
                type="radio"
                name="mode"
                value={m.value}
                checked={mode === m.value}
                onChange={() => setMode(m.value)}
              />
              <span>
                <span className="option__label">{m.label}</span>
                <span className="option__hint">{m.hint}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <label className="checkbox">
        <input type="checkbox" checked={refresh} onChange={(e) => setRefresh(e.target.checked)} />
        Bypass the EOIR API cache
      </label>
      <MutationError mutation={start} />
      <div className="cluster" data-justify="end">
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="btn" data-variant="primary" {...blocked}>
          Start run
        </button>
      </div>
    </form>
  );
}
