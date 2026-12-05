import { formatPercent, type Tone } from "../lib/format";

/** Show a decorative progress or usage bar; the count is always shown as text beside it. */
export function Meter({ percent, tone, size }: { percent: number; tone?: Tone; size?: "small" }) {
  return (
    <div className="meter" data-tone={tone} data-size={size} aria-hidden="true">
      <div className="meter__fill" style={{ inlineSize: `${Math.max(0, Math.min(100, percent))}%` }} />
    </div>
  );
}

/** Show a short bar with its percent, for a table cell. */
export function PercentMeter({ percent }: { percent: number }) {
  return (
    <div className="with-icon">
      <Meter percent={percent} size="small" />
      {formatPercent(percent)}
    </div>
  );
}
