import type { Failed } from "#lib/status/queries.js";

type Read = Failed & { isError: boolean; isSuccess: boolean };

/** The last failure of a query, until a read succeeds. Called while a component is set up. */
export function lastFailure(read: () => Read): { readonly current: Failed | null } {
  // A query that never read anything drops its error while it reads again; the failure stays.
  let failure = $state.raw<Failed | null>(null);
  $effect(() => {
    // All four are read before branching: TanStack follows only fields that were read.
    const { isError, isSuccess, error, errorUpdatedAt } = read();
    if (isError) failure = { error, errorUpdatedAt };
    else if (isSuccess) failure = null;
  });
  return {
    get current() {
      return failure;
    },
  };
}
