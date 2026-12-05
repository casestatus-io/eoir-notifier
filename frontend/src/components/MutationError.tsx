import { errorMessage } from "../lib/errors";

/** Show a failed mutation's API error detail, else a generic message. */
export function MutationError({ mutation }: { mutation: { isError: boolean; error: unknown } }) {
  if (!mutation.isError) return null;
  return (
    <p className="form-error" role="alert">
      {errorMessage(mutation.error)}
    </p>
  );
}
