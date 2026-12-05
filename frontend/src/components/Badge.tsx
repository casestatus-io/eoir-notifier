import type { ReactNode } from "react";

export function Badge({ children, tone, title }: { children: ReactNode; tone?: "danger"; title?: string }) {
  return (
    <span className="badge" data-tone={tone} title={title}>
      {children}
    </span>
  );
}
