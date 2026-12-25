<!-- One gate's mismatches, a dot each, with the ones that got through lit and scattered evenly. -->
<script lang="ts">
  import type { Snippet } from "svelte";

  import { clamp, seeded } from "#lib/maths.ts";

  type Props = {
    title: string;
    label: string; // says what the drawing shows
    total: number;
    passed: number;
    children: Snippet;
  };

  let { title, label, total, passed, children }: Props = $props();

  // 640 until the drawing can measure itself. Its height follows its width in CSS.
  let width = $state(640);

  const lit = $derived.by(() => {
    const random = seeded(total);
    return new Set(
      Array.from({ length: passed }, (_, i) =>
        Math.floor((i + 0.1 + 0.8 * random()) * (total / passed)),
      ),
    );
  });
  const perRow = $derived(clamp(Math.floor(width / 14), 18, 35));
  const gap = $derived(width / perRow);
  const height = $derived(Math.ceil(total / perRow) * gap);
</script>

<div>
  <h3>{title}</h3>
  <svg
    role="img"
    aria-label={label}
    viewBox="0 0 {width} {height}"
    style="--dots: {total}"
    bind:clientWidth={null, (now) => now && (width = now)}
  >
    {#each { length: total }, i (i)}
      <circle
        cx={((i % perRow) + 0.5) * gap}
        cy={(Math.floor(i / perRow) + 0.5) * gap}
        r={gap * (lit.has(i) ? 0.36 : 0.2)}
        fill={lit.has(i) ? "var(--color-bright)" : "var(--color-dim)"}
      />
    {/each}
  </svg>
  {@render children()}
</div>

<style src="./Gate.css"></style>
