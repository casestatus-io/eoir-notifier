import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { systemQuery, useSetPaused } from "../api/queries";
import { ConfigSource } from "../components/ConfigSource";
import { EmptyState } from "../components/EmptyState";
import { PageHead } from "../components/PageHead";
import { Status } from "../components/Status";
import { DASH, formatCount, formatDateTime, formatUpcoming, plural } from "../lib/format";
import { MODE_LABELS } from "../lib/runs";

export function SystemPage() {
  const system = useQuery(systemQuery());
  const s = system.data;
  return (
    <div className="flow" data-space="xlarge">
      <PageHead>
        <h1 className="page-title grow">System</h1>
        <ConfigSource />
      </PageHead>
      {system.isError && !s && <EmptyState>Couldn't load system info.</EmptyState>}
      {s && (
        <>
          <Section
            title="Schedule"
            action={s.schedule.entries.length > 0 && <PauseButton paused={s.schedule.paused} />}
          >
            {s.schedule.entries.map((e) => (
              <div key={e.name} className="row" data-layout="schedule">
                <dt className="mono">{e.name}</dt>
                <dd className="mono">{e.cron}</dd>
                <dd>{MODE_LABELS[e.mode]}</dd>
                <dd>{s.schedule.paused ? "Paused" : `Next ${formatUpcoming(e.next_run_at)}`}</dd>
              </div>
            ))}
            <Row label="Timezone">
              <span className="mono">{s.schedule.timezone}</span>
            </Row>
          </Section>
          <Section title="Settings">
            <Row label="Organizations" action={<Link to="/sheets">Sheets</Link>}>
              {formatCount(s.n_organizations)}, with {plural(s.n_sheets, "sheet")}
            </Row>
            <Row label="Default recipient limit">{formatCount(s.settings.default_recipient_limit)}</Row>
            <Row label="Case limit grace">{formatCount(s.settings.case_limit_grace)}</Row>
            <Row label="Run history kept">{plural(s.settings.run_retention_days, "day")}</Row>
            <Row label="Concurrent lookups">{formatCount(s.settings.lookup_concurrency)}</Row>
            <Row label="eoir-api">
              <span className="mono">{s.eoir_api_url}</span>
            </Row>
            <Row label="Mailgun domain">
              <span className="mono">{s.mailgun_domain}</span>
            </Row>
          </Section>
          <Section title="Build">
            <Row label="Commit">
              <span className="mono">{s.commit?.slice(0, 7) ?? DASH}</span>
            </Row>
            <Row label="Started">{formatDateTime(s.started_at)}</Row>
            <Row label="Worker">
              {s.worker.running ? <Status status="done" label="Running" /> : <Status status="failed" label="Stopped" />}
            </Row>
          </Section>
        </>
      )}
    </div>
  );
}

function PauseButton({ paused }: { paused: boolean }) {
  const setPaused = useSetPaused();
  return (
    <button
      type="button"
      className="btn"
      disabled={setPaused.isPending}
      onClick={() => setPaused.mutate({ body: { paused: !paused } })}
    >
      {paused ? "Resume all schedules" : "Pause all schedules"}
    </button>
  );
}

function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="section-head cluster">
        <h2 className="section-head__title grow">{title}</h2>
        {action}
      </div>
      <dl>{children}</dl>
    </section>
  );
}

function Row({ label, action, children }: { label: string; action?: ReactNode; children: ReactNode }) {
  return (
    <div className="row" data-layout="kv">
      <dt>{label}</dt>
      <dd>{children}</dd>
      <dd>{action}</dd>
    </div>
  );
}
