import { ExternalLink } from "lucide-react";

export function SheetLink({ spreadsheetId, label }: { spreadsheetId: string; label: string }) {
  return (
    <a
      className="icon-link"
      data-size="small"
      href={`https://docs.google.com/spreadsheets/d/${encodeURIComponent(spreadsheetId)}`}
      target="_blank"
      rel="noreferrer"
      aria-label={`Open ${label} in Google Sheets`}
    >
      <ExternalLink className="icon" data-size="small" aria-hidden="true" />
    </a>
  );
}
