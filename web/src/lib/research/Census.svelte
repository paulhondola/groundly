<!-- What kinds of page were counted: 100 dots, one for every hundredth of the pages. -->
<script lang="ts">
  import { CENSUS, CENSUS_NOTE } from "./results.ts";

  const [WIDTH, GAP, R] = [400, 20, 6.4];
  const GREY = "var(--color-dim)";
  const { picture, mixed, text, blank, pages, files, source } = CENSUS;

  const dots = (
    [
      ["picture", picture],
      ["mixed", mixed],
      ["text", text],
      ["blank", blank],
    ] as const
  )
    .flatMap(([kind, count]) => Array.from({ length: count }, () => kind))
    .map((kind, i) => ({ kind, x: (Math.floor(i / 5) + 0.5) * GAP, y: ((i % 5) + 0.5) * GAP }));
</script>

<div class="census">
  <svg
    id="census"
    role="img"
    aria-label="Of every 100 pages, {text} carry their own text, {picture} are only a picture, {mixed} are mixed and {blank} are blank"
    viewBox="0 0 {WIDTH} {GAP * 5}"
  >
    {#each dots as { kind, x, y }, i (i)}
      {#if kind === "blank"}
        <circle cx={x} cy={y} r={R - 0.8} fill="none" stroke={GREY} stroke-width="1.6" />
      {:else}
        <circle cx={x} cy={y} r={R} fill={kind === "picture" ? "var(--color-bright)" : GREY} />
        {#if kind === "mixed"}<path d="M{x} {y - R}a{R} {R} 0 0 0 0 {2 * R}z" fill="var(--color-bright)" />{/if}
      {/if}
    {/each}
  </svg>
  <div>
    <p class="lead mt-0">
      Of every 100 pages across {files} PDFs, {picture} are pictures with no text behind them. Without
      OCR, search can’t see them at all.
    </p>
    <ul class="key">
      <li><i class="a"></i>{picture} only a picture</li>
      <li><i class="b"></i>{mixed} text with a large image</li>
      <li><i class="c"></i>{text} carry their own text</li>
      <li><i class="d"></i>{blank} blank</li>
    </ul>
    <p class="src">
      {pages.toLocaleString("en-US")} pages counted in November 2026. {CENSUS_NOTE}
      <a href={source.href}>{source.label}</a>
    </p>
  </div>
</div>

<style src="./Census.css"></style>
