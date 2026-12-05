import type { RunSummary } from "../api/gen";
import { useCancelRun } from "../api/queries";
import { plural } from "../lib/format";
import { sheetsLeft } from "../lib/runs";
import { Dialog } from "./Dialog";
import { MutationError } from "./MutationError";

function consequence(run: RunSummary): string {
  if (run.status === "queued") return "The run hasn't started and won't.";
  const left = sheetsLeft(run);
  const rest = left ? ` ${plural(left, "sheet")} won't run.` : "";
  return `Stops after the current case.${rest}`;
}

export function CancelDialog({ run, open, onClose }: { run: RunSummary; open: boolean; onClose: () => void }) {
  const cancel = useCancelRun();
  return (
    <Dialog open={open} onClose={onClose} title="Cancel run?" role="alertdialog" size="small">
      <p className="dialog__text">{consequence(run)}</p>
      <MutationError mutation={cancel} />
      <div className="dialog__actions cluster" data-justify="end">
        <button type="button" className="btn" onClick={onClose}>
          Keep running
        </button>
        <button
          type="button"
          className="btn"
          data-variant="danger"
          disabled={cancel.isPending}
          onClick={() => cancel.mutate({ path: { run_id: run.id } }, { onSuccess: onClose })}
        >
          Cancel run
        </button>
      </div>
    </Dialog>
  );
}
