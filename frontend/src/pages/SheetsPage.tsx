import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import { RefreshCw } from "lucide-react";
import type { OrganizationView, SheetView } from "../api/gen";
import { sheetsQuery, useRefreshCounts, useRunBlocked } from "../api/queries";
import { Badge } from "../components/Badge";
import { ConfigSource } from "../components/ConfigSource";
import { EmptyState } from "../components/EmptyState";
import { Meter } from "../components/Meter";
import { MutationError } from "../components/MutationError";
import { useNewRun } from "../components/NewRunDialog";
import { PageHead } from "../components/PageHead";
import { SheetLink } from "../components/SheetLink";
import { formatCount, formatUpcoming, usagePercent, usageTone } from "../lib/format";

export function SheetsPage() {
  const sheets = useQuery(sheetsQuery());
  const refresh = useRefreshCounts();
  const countedAt = sheets.data?.counted_at;
  const refreshTitle = `Refresh counts (${countedAt ? `counted ${formatUpcoming(countedAt)}` : "never counted"})`;
  return (
    <div className="flow" data-space="small">
      <PageHead>
        <h1 className="page-title grow">Sheets</h1>
        <ConfigSource />
        <button
          type="button"
          className="btn"
          data-shape="square"
          aria-label="Refresh counts"
          title={refreshTitle}
          disabled={refresh.isPending}
          aria-busy={refresh.isPending}
          onClick={() => refresh.mutate({})}
        >
          <RefreshCw className="icon" aria-hidden="true" />
        </button>
      </PageHead>
      <MutationError mutation={refresh} />
      {sheets.isError && !sheets.data && <EmptyState>Couldn't load sheets.</EmptyState>}
      {sheets.data &&
        (sheets.data.organizations.length ? (
          <div className="table-scroll">
            <div className="sheet-list">
              <div className="row" data-layout="sheet" data-head aria-hidden="true">
                <span />
                <span className="numeric">Cases</span>
                <span className="numeric">Recipients</span>
                <span />
              </div>
              {sheets.data.organizations.map((c) => (
                <Organization key={c.name} organization={c} />
              ))}
            </div>
          </div>
        ) : (
          <EmptyState>No organizations in config.toml.</EmptyState>
        ))}
    </div>
  );
}

function Organization({ organization: c }: { organization: OrganizationView }) {
  const caseTone = usageTone(c.cases, c.case_limit);
  const overRecipients = c.recipients > c.recipient_limit;
  const headingId = useId();
  return (
    <section className="organization" aria-labelledby={headingId}>
      <div className="row section-head" data-layout="sheet" data-organization>
        <h2 id={headingId} className="section-head__title with-icon">
          {c.name}
          {c.blocked && (
            <Badge tone="danger" title={c.block_reason ?? undefined}>
              Blocked
            </Badge>
          )}
        </h2>
        <span className="organization__usage numeric" data-tone={caseTone}>
          <span title={c.case_limit == null ? "unlimited" : undefined}>
            {formatCount(c.cases)}
            {c.case_limit != null && ` / ${formatCount(c.case_limit)}`}
            <span className="visually-hidden"> cases</span>
          </span>
          {c.case_limit != null && <Meter percent={usagePercent(c.cases, c.case_limit)} tone={caseTone} />}
        </span>
        <span className="organization__usage numeric" data-tone={overRecipients ? "over" : undefined}>
          {formatCount(c.recipients)} / {formatCount(c.recipient_limit)}
          <span className="visually-hidden"> recipients</span>
        </span>
        <span />
      </div>
      {c.sheets.map((s) => (
        <SheetRow key={s.key} organization={c} sheet={s} />
      ))}
    </section>
  );
}

function SheetRow({ organization, sheet: s }: { organization: OrganizationView; sheet: SheetView }) {
  const openNewRun = useNewRun();
  const blocked = useRunBlocked();
  // a disabled or uncounted sheet needs a silent baseline run first
  const needsBaseline = !s.enabled || s.case_count == null;
  return (
    <div className="row" data-layout="sheet" data-muted={needsBaseline || undefined}>
      <span className="row__name with-icon" data-space="small">
        <span className="strong">{s.label}</span>
        <SheetLink sheetKey={s.key} label={s.label} />
        {!s.enabled && <Badge>Disabled</Badge>}
        {s.count_error_type && (
          <Badge tone="danger" title={s.count_error_type}>
            Count failed
          </Badge>
        )}
      </span>
      <span className="numeric">{formatCount(s.case_count)}</span>
      <span className="numeric">{formatCount(s.recipient_count)}</span>
      <span className="numeric">
        <button
          type="button"
          className="btn"
          data-size="small"
          {...blocked}
          aria-label={`${needsBaseline ? "Silent run" : "Run"} ${organization.name}, ${s.label}`}
          onClick={() => openNewRun({ sheetKey: s.key, mode: needsBaseline ? "silent" : "normal" })}
        >
          {needsBaseline ? "Silent run" : "Run…"}
        </button>
      </span>
    </div>
  );
}
