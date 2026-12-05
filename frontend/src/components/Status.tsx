import type { SheetState } from "../api/gen";
import { PercentMeter } from "./Meter";
import { type DisplayStatus, STATUS_LABELS } from "../lib/runs";

type AnyStatus = DisplayStatus | SheetState;

/** Show a status as one colored word, or as a bar with its percent when `percent` is given. */
export function Status({
  status,
  label,
  title,
  percent,
}: {
  status: AnyStatus;
  label?: string;
  title?: string;
  percent?: number | null;
}) {
  const text = label ?? STATUS_LABELS[status];
  if (percent != null) {
    return (
      <>
        <span className="visually-hidden">{text}</span>
        <PercentMeter percent={percent} />
      </>
    );
  }
  return (
    <span className="status" data-status={status} title={title}>
      {text}
    </span>
  );
}
