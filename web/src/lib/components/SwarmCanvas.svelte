<script lang="ts">
  import { untrack } from "svelte";
  import type { HTMLCanvasAttributes } from "svelte/elements";
  import { prefersReducedMotion } from "svelte/motion";

  import type { AgentId, SwarmObject } from "#lib/swarm/dots.ts";
  import { Swarm, type Frame } from "#lib/swarm/swarm.ts";

  type Props = {
    object: SwarmObject;
    agent?: AgentId;
    count?: number;
    frame?: () => Frame;
    paused?: boolean; // acted on only when it changes, so reduced motion decides until then
    label?: string; // without one the canvas is hidden from screen readers
    swarm?: Swarm; // bindable: a story scrubs it directly
  } & HTMLCanvasAttributes;

  let {
    object,
    agent,
    count,
    frame,
    paused,
    label,
    swarm = $bindable(),
    ...attributes
  }: Props = $props();

  // What the swarm was last told, so that an effect tells it only about a change.
  let shown: { object: SwarmObject; agent?: AgentId };
  let held: boolean | undefined;
  let calm: boolean;

  // untrack: an attachment runs again when state it read changes, which would build a new swarm.
  function attach(canvas: HTMLCanvasElement) {
    return untrack(() => {
      const created = new Swarm(canvas, { object, agent, count, frame });
      shown = { object, agent };
      held = paused;
      calm = prefersReducedMotion.current;
      swarm = created;
      return () => created.destroy();
    });
  }

  $effect(() => {
    const next = { object, agent };
    untrack(() => {
      if (!swarm || (next.object === shown.object && next.agent === shown.agent)) return;
      shown = next;
      swarm.show(next.object, next.agent);
    });
  });

  $effect(() => {
    const next = paused;
    untrack(() => {
      if (!swarm || next === held) return;
      held = next;
      if (next !== undefined) swarm.pause(next);
    });
  });

  // The setting can change while the page is open. Turned off, it leaves the dots as paused says.
  $effect(() => {
    const next = prefersReducedMotion.current;
    untrack(() => {
      if (!swarm || next === calm) return;
      calm = next;
      swarm.calm(next);
      swarm.pause(next || !!paused);
    });
  });
</script>

<canvas
  {...attributes}
  role={label ? "img" : undefined}
  aria-label={label}
  aria-hidden={label ? undefined : true}
  {@attach attach}
></canvas>
