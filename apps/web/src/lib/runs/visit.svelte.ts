/** When the current route was entered. A run that ended since then still shows its strip. */
let entered = $state(Date.now());

export const enteredAt = () => entered;

export function enter(): void {
  entered = Date.now();
}
