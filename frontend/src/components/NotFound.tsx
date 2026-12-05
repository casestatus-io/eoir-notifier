import { Link } from "@tanstack/react-router";

export function NotFound() {
  return (
    <div className="empty">
      <p>Page not found.</p>
      <Link to="/">Back to runs</Link>
    </div>
  );
}
