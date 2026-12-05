/** Show a failed mutation's API error detail, else a generic message. */
export function MutationError({ mutation }: { mutation: { isError: boolean; error: unknown } }) {
  if (!mutation.isError) return null;
  const detail = (mutation.error as { detail?: unknown } | null)?.detail;
  return (
    <p className="form-error" role="alert">
      {typeof detail === "string" ? detail : "Request failed"}
    </p>
  );
}
