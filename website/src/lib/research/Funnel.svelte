<!-- 50 passages from each search, 12 to the reranker, 8 returned. The bright dot is page 35. -->
<script lang="ts">
  // 640 until the drawing can measure itself. Its height follows its width in CSS.
  let width = $state(640);

  const gap = $derived(Math.min(13, width / 40));
  const height = $derived(gap * 10 + 62);
  const middle = $derived(gap * 5.3);
  const pool = $derived(width * 0.66);
  const last = $derived(width * (width < 420 ? 0.89 : 0.93));

  const grid = (count: number, across: number, left: number, top: number, bright: number) =>
    Array.from({ length: count }, (_, i) => ({
      cx: left + (i % across) * gap,
      cy: top + Math.floor(i / across) * gap,
      on: i === bright,
    }));
  const dots = $derived([
    ...[1, 0, 1].flatMap((bright, list) =>
      grid(50, 5, gap * (0.6 + list * 5.7), middle - gap * 4.5, bright),
    ),
    ...grid(12, 3, pool - gap, middle - gap * 1.5, 2),
    ...grid(8, 2, last - gap * 0.5, middle - gap * 1.5, 0),
  ]);
  const arrows = $derived([
    [gap * 17.6, pool - gap * 2.2],
    [pool + gap * 2.2, last - gap * 1.7],
  ]);
  const labels = $derived([
    [gap * 8.4, "50 + 50 + 50", "from each list"],
    [pool, "12", "reranked"],
    [last, "8", "returned"],
  ] as const);
</script>

<div>
  <svg
    id="funnel"
    role="img"
    aria-label="Fifty passages from each of the three lists, twelve to the reranker, eight returned"
    viewBox="0 0 {width} {height}"
    bind:clientWidth={null, (now) => now && (width = now)}
  >
    {#each dots as { cx, cy, on }, i (i)}
      <circle {cx} {cy} r={gap * (on ? 0.52 : 0.3)} fill={on ? "var(--color-bright)" : "var(--color-quiet)"} />
    {/each}
    {#each arrows as [from, to], i (i)}
      <path
        d="M{from} {middle}H{to - 7}"
        stroke="var(--color-quiet)"
        stroke-width="2"
        stroke-dasharray="2 5"
      /><path d="M{to - 8} {middle - 5}l8 5l-8 5z" fill="var(--color-quiet)" />
    {/each}
    {#each labels as [x, count, text] (text)}
      <text {x} y={height - 28} text-anchor="middle" font-size="15" font-weight="600" fill="var(--color-ink)"
        >{count}</text
      ><text {x} y={height - 8} text-anchor="middle" font-size="13" fill="var(--color-mute)">{text}</text>
    {/each}
  </svg>
</div>

<style>
  div {
    container-type: inline-size;
  }
  svg {
    display: block;
    width: 100%;
    overflow: visible; /* A reader's own letter spacing can take a label past the edge. */
    /* Rounded, as the drawing's measured width is. */
    height: calc(min(13px, round(100cqw, 1px) / 40) * 10 + 62px);
    font-family: var(--font-sans);
  }
</style>
