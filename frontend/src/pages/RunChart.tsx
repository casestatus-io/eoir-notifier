import { memo, useMemo } from "react";
import {
  Bar,
  type BarShapeProps,
  ComposedChart,
  Line,
  Rectangle,
  ResponsiveContainer,
  Tooltip,
  type TooltipContentProps,
  XAxis,
  YAxis,
} from "recharts";
import type { RunPoint, RunStatus } from "../api/gen";
import { useNow } from "../components/useNow";
import { formatCount, formatDateTime, formatDuration, secondsSince } from "../lib/format";
import { isDaily, STATUS_LABELS } from "../lib/runs";

type Point = {
  id: number;
  startedAt: string;
  hours: number;
  cases: number | null;
  status: RunStatus;
};

const FILLS: Partial<Record<RunStatus, string>> = {
  failed: "var(--color-danger)",
  running: "var(--color-run-light)",
  cancelled: "var(--color-subtle)",
};

function StatusBar(props: BarShapeProps) {
  const { status } = props.payload as Point;
  return <Rectangle {...props} fill={FILLS[status] ?? "var(--color-run)"} />;
}

const LIVE_TICK_MS = 30_000;
const MARGIN = { top: 4, right: 0, bottom: 0, left: 0 };
const X_AXIS_LINE = { stroke: "var(--color-border)" };
const CURSOR = { fill: "var(--color-hover)" };
const Y_AXIS = { interval: 0, axisLine: false, tickLine: false, width: 28 } as const;

/** Return round axis ticks from 0 to just above `max`. */
function ticks(max: number, step: number): number[] {
  const top = Math.max(step * 2, Math.ceil(max / (step * 2)) * step * 2);
  return [0, top / 2, top];
}

function hoursTick(h: number): string {
  return h ? `${h}h` : "0";
}

function casesTick(n: number): string {
  return n >= 1000 ? `${n / 1000}k` : String(n);
}

type Props = { series: RunPoint[] | undefined; liveId?: number; liveStartedAt?: string | null };

/** Chart daily run times as bars and cases processed as a line; failed runs are red. */
function RunChart({ series, liveId, liveStartedAt }: Props) {
  const now = useNow(Boolean(liveStartedAt), LIVE_TICK_MS);
  const daily = useMemo(() => {
    const points: Point[] = (series ?? []).filter(isDaily).map((p) => ({
      id: p.id,
      startedAt: p.started_at,
      hours: p.duration_seconds / 3600,
      cases: p.cases,
      status: p.status,
    }));
    return {
      points,
      maxHours: Math.max(0, ...points.map((p) => p.hours)),
      caseTicks: ticks(Math.max(0, ...points.map((p) => p.cases ?? 0)), 1000),
    };
  }, [series]);
  if (!series) return <div className="chart" />;
  const live: Point | null =
    liveId != null && liveStartedAt
      ? { id: liveId, startedAt: liveStartedAt, hours: (secondsSince(liveStartedAt, now) ?? 0) / 3600, cases: null, status: "running" }
      : null;
  const points = live ? [...daily.points, live] : daily.points;
  if (!points.length) {
    return (
      <div className="chart" data-empty>
        <p className="muted">No daily runs in the last 30 days.</p>
      </div>
    );
  }
  const hourTicks = ticks(Math.max(daily.maxHours, live?.hours ?? 0), 1);
  const { caseTicks } = daily;
  return (
    <div className="chart flow" data-space="small">
      <div className="chart__plot">
        <ResponsiveContainer width="100%" height={130}>
          <ComposedChart data={points} margin={MARGIN} barCategoryGap="30%">
            <XAxis dataKey="id" tick={false} tickLine={false} axisLine={X_AXIS_LINE} height={1} />
            <YAxis yAxisId="hours" ticks={hourTicks} domain={[0, hourTicks[2]]} tickFormatter={hoursTick} {...Y_AXIS} />
            <YAxis
              yAxisId="cases"
              orientation="right"
              ticks={caseTicks}
              domain={[0, caseTicks[2]]}
              tickFormatter={casesTick}
              {...Y_AXIS}
            />
            <Tooltip content={ChartTooltip} cursor={CURSOR} isAnimationActive={false} />
            <Bar
              yAxisId="hours"
              dataKey="hours"
              radius={2}
              maxBarSize={14}
              isAnimationActive={false}
              shape={StatusBar}
            />
            <Line
              yAxisId="cases"
              dataKey="cases"
              stroke="var(--color-cases)"
              strokeWidth={2}
              dot={false}
              activeDot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <ul className="chart__legend cluster" aria-hidden="true">
        <li className="with-icon" data-space="small">
          <span className="swatch" data-series="run" />
          Run time
        </li>
        <li className="with-icon" data-space="small">
          <span className="swatch" data-series="cases" />
          Cases
        </li>
        <li className="with-icon" data-space="small">
          <span className="swatch" data-series="failed" />
          Failed
        </li>
      </ul>
      <table className="visually-hidden">
        <caption>Daily runs, last 30 days</caption>
        <thead>
          <tr>
            <th>Started</th>
            <th>Duration</th>
            <th>Cases</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.id}>
              <td>{formatDateTime(p.startedAt)}</td>
              <td>{formatDuration(p.hours * 3600)}</td>
              <td>{formatCount(p.cases)}</td>
              <td>{STATUS_LABELS[p.status]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ChartTooltip({ active, payload }: TooltipContentProps) {
  const point = payload?.[0]?.payload as Point | undefined;
  if (!active || !point) return null;
  return (
    <div className="chart-tooltip tabular">
      <div className="chart-tooltip__date">{formatDateTime(point.startedAt)}</div>
      <div>
        {formatDuration(point.hours * 3600)}, {STATUS_LABELS[point.status]}
      </div>
      {point.cases != null && <div className="muted">{formatCount(point.cases)} cases</div>}
    </div>
  );
}

export default memo(RunChart);
