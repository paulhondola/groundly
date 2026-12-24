<!-- The queries whose right page changed place: a circle before, an arrow after. -->
<script lang="ts">
  import { improved, MOVES_LABEL, SPLITTER } from "./results.ts";

  // 640 until the drawing can measure itself.
  let width = $state(640);

  const FIRST_WORSE = SPLITTER.moves.filter(improved).length;
  const y = (i: number) => 50 + i * 31 + (i >= FIRST_WORSE ? 16 : 0);
  const height = y(SPLITTER.moves.length - 1) + 24;

  const narrow = $derived(width < 420);
  const x = (place: number | null) => {
    const [left, right] = [74, narrow ? 30 : 44];
    return left + ((width - left - right) * ((place ?? 9) - 1)) / 8;
  };
</script>

<svg
  id="moves"
  role="img"
  aria-label={MOVES_LABEL}
  viewBox="0 0 {width} {height}"
  style="height: {height}px"
  bind:clientWidth={null, (now) => now && (width = now)}
>
  {#each [1, 2, 3, 4, 5, 6, 7, 8, narrow ? "Miss" : "Missed"] as label, i (i)}
    <line x1={x(i + 1)} x2={x(i + 1)} y1="30" y2={height - 8} stroke="var(--color-line)" /><text
      x={x(i + 1)}
      y="18"
      text-anchor="middle"
      font-size="14"
      fill="var(--color-mute)">{label}</text
    >
  {/each}
  {#each SPLITTER.moves as move, i (move.query)}
    {@const up = improved(move)}
    {@const from = x(move.before)}
    {@const to = x(move.after)}
    {@const at = y(i)}
    {@const way = up ? -1 : 1}
    <text x="0" y={at + 5} font-size="14" fill="var(--color-mute)">Query {move.query}</text><line
      x1={from}
      x2={to - way * 9}
      y1={at}
      y2={at}
      stroke={up ? "var(--color-ink)" : "var(--color-quiet)"}
      stroke-width="2.5"
      stroke-dasharray={up ? undefined : "3 5"}
    /><circle
      cx={from}
      cy={at}
      r="5.5"
      fill="var(--color-panel)"
      stroke="var(--color-mute)"
      stroke-width="1.8"
    /><path
      d="M{to - way * 3} {at - 7}l{way * 10} 7l{-way * 10} 7z"
      fill={up ? "var(--color-bright)" : "var(--color-mute)"}
    />
  {/each}
</svg>

<style>
  svg {
    display: block;
    width: 100%;
    font-family: var(--font-sans);
  }
</style>
