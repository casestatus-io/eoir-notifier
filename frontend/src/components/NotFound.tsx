import { Link } from "@tanstack/react-router";
import { EmptyState } from "./EmptyState";

export function NotFound() {
  return <EmptyState action={<Link to="/">Back to runs</Link>}>Page not found.</EmptyState>;
}
