import { memo, useMemo } from "react";
import {
  Bar,
  BarChart,
  type BarShapeProps,
  Rectangle,
  ResponsiveContainer,
  Tooltip,
  type TooltipContentProps,
  XAxis,
  YAxis,
} from "recharts";
import type { RunPoint, RunStatus, RunSummary } from "../api/gen";
import { useNow } from "../components/useNow";
import { formatCount, formatDateTime, formatDuration } from "../lib/format";
import { activeSeconds, isDaily, STATUS_LABELS } from "../lib/runs";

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

/** Return even axis ticks from 0 to just above `max` hours. */
function ticks(max: number): number[] {
  const top = Math.max(2, Math.ceil(max / 2) * 2);
  return [0, top / 2, top];
}

function hoursTick(h: number): string {
  return h ? `${h}h` : "0";
}

type Props = { series: RunPoint[] | undefined; live?: RunSummary | null };

/** Chart daily run times as bars; failed runs are red. */
function RunChart({ series, live: run }: Props) {
  const now = useNow(Boolean(run?.started_at), LIVE_TICK_MS);
  const daily = useMemo(() => {
    const points: Point[] = (series ?? []).filter(isDaily).map((p) => ({
      id: p.id,
      startedAt: p.started_at,
      hours: p.duration_seconds / 3600,
      cases: p.cases,
      status: p.status,
    }));
    return { points, maxHours: Math.max(0, ...points.map((p) => p.hours)) };
  }, [series]);
  if (!series) return <div className="chart" />;
  const live: Point | null =
    run?.started_at
      ? { id: run.id, startedAt: run.started_at, hours: (activeSeconds(run, now) ?? 0) / 3600, cases: null, status: "running" }
      : null;
  const points = live ? [...daily.points, live] : daily.points;
  if (!points.length) return null;
  const hourTicks = ticks(Math.max(daily.maxHours, live?.hours ?? 0));
  return (
    <div className="chart flow" data-space="small">
      <div className="chart__plot">
        <ResponsiveContainer width="100%" height={130}>
          <BarChart data={points} margin={MARGIN} barCategoryGap="30%">
            <XAxis dataKey="id" tick={false} tickLine={false} axisLine={X_AXIS_LINE} height={1} />
            <YAxis ticks={hourTicks} domain={[0, hourTicks[2]]} tickFormatter={hoursTick} {...Y_AXIS} />
            <Tooltip content={ChartTooltip} cursor={CURSOR} isAnimationActive={false} />
            <Bar dataKey="hours" radius={2} maxBarSize={14} isAnimationActive={false} shape={StatusBar} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <ul className="chart__legend cluster" aria-hidden="true">
        <li className="with-icon" data-space="small">
          <span className="swatch" data-series="run" />
          Run time
        </li>
        <li className="with-icon" data-space="small">
          <span className="swatch" data-series="failed" />
          Failed
        </li>
      </ul>
      <div className="visually-hidden">
        <table>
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
