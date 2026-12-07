import type { ReactNode } from "react";

export function EmptyState({
  icon,
  title,
  action,
  children,
}: {
  icon?: ReactNode;
  title?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="empty">
      {icon}
      {title && <h2 className="empty__title">{title}</h2>}
      <p>{children}</p>
      {action && <div className="empty__action">{action}</div>}
    </div>
  );
}
