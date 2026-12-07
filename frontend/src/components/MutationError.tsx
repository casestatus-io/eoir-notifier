import { errorMessage } from "../lib/errors";

export function MutationError({ mutation }: { mutation: { isError: boolean; error: unknown } }) {
  if (!mutation.isError) return null;
  return (
    <p className="form-error" role="alert">
      {errorMessage(mutation.error)}
    </p>
  );
}
