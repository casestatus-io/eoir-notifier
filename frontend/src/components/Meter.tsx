import type { Tone } from "../lib/format";

/** Show a decorative progress or usage bar; the count is always shown as text beside it. */
export function Meter({ percent, tone }: { percent: number; tone?: Tone }) {
  return (
    <div className="meter" data-tone={tone} aria-hidden="true">
      <div className="meter__fill" style={{ inlineSize: `${Math.max(0, Math.min(100, percent))}%` }} />
    </div>
  );
}
