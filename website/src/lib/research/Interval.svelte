<!-- The change in MRR with its 95% interval, on a scale from -0.1 to 0.1. -->
<script lang="ts">
  import { INTERVAL_LABEL, SPLITTER } from "./results.ts";

  // 640 until the drawing can measure itself.
  let width = $state(640);

  const { low, middle, high } = SPLITTER.change;
  const x = (value: number) => 16 + ((width - 32) * (value + 0.1)) / 0.2;
  const signed = (value: number) =>
    `${value < 0 ? "−" : value > 0 ? "+" : ""}${Math.abs(value).toFixed(value ? 2 : 0)}`;
  const bars = $derived([
    [x(low), x(high), 27, 27],
    [x(low), x(low), 19, 35],
    [x(high), x(high), 19, 35],
  ]);
</script>

<svg
  id="interval"
  role="img"
  aria-label={INTERVAL_LABEL}
  viewBox="0 0 {width} 74"
  bind:clientWidth={null, (now) => now && (width = now)}
>
  <line x1={x(0)} x2={x(0)} y1="6" y2="48" stroke="var(--color-mute)" stroke-dasharray="3 4" />
  {#each bars as [x1, x2, y1, y2], i (i)}
    <line {x1} {x2} {y1} {y2} stroke="var(--color-ink)" stroke-width="3" />
  {/each}
  <circle cx={x(middle)} cy="27" r="7" fill="var(--color-bright)" />
  {#each [low, 0, high] as value (value)}
    <text x={x(value)} y="66" text-anchor="middle" font-size="14" fill="var(--color-mute)"
      >{signed(value)}</text
    >
  {/each}
</svg>

<style>
  svg {
    display: block;
    width: 100%;
    height: 74px;
    font-family: var(--font-sans);
  }
</style>
