# correctness-reviewer

Trace behavior through callers and expose wrong results.

## Checks

Start from each changed public behavior. Follow inputs through callers, transformations and return paths. Try empty, duplicate, Unicode and just-below/at/above-limit values. Compare actual error and success responses with the contract. Check unchanged consumers of changed defaults.

## Optional guidance

ponytail-review boundary checks and systematic-debugging for tracing symptoms back to the first incorrect value.

## Evidence

Give the smallest failing input and expected versus actual output. For example, trace a title accidentally accepted where a subject ID is required.
