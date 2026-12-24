<!-- Six invented pages ranked by each search, combined and reranked. One page is followed. -->
<script lang="ts">
  import {
    columns,
    explain,
    headline,
    PAGES,
    place,
    rank,
    SEARCHES,
    TARGET,
    TITLES,
    worth,
  } from "./ranking.ts";

  const BUTTONS = ["Keywords (BM25)", "Meaning (dense)", "Weighted terms (sparse)"];

  let enabled = $state([true, true, true]);
  let rerank = $state(true);
  let followed = $state(TARGET);
  // What the drawing is given until it can measure itself, so the built HTML holds it.
  let width = $state(640);
  let height = $state(430);

  const ranking = $derived(rank(enabled, rerank));
  const shown = $derived(columns(ranking));
  const narrow = $derived(width < 520);
  const side = $derived(narrow ? 34 : 70);
  const x = (column: number) => side + ((width - 2 * side) * column) / (shown.length - 1);
  const y = (row: number) => 78 + ((height - 118) * row) / 5;

  // The followed page is drawn last, so it stays on top.
  const lines = $derived(
    [...PAGES]
      .sort((a, b) => Number(a === followed) - Number(b === followed))
      .map((page) => {
        const points = shown.map(
          ({ order }, i) => [x(i), y(order.indexOf(page))] as [number, number],
        );
        let d = `M${points[0]}`;
        for (let i = 1; i < points.length; i++) {
          const middle = (points[i - 1][0] + points[i][0]) / 2;
          d += `C${middle} ${points[i - 1][1]} ${middle} ${points[i][1]} ${points[i]}`;
        }
        const places = shown.map(({ name, order }) => `${name} ${place(order, page)}`).join(", ");
        return { page, points, d, places, on: page === followed };
      }),
  );
  const label = $derived(
    shown
      .map(({ name, order }) => `${name}: ${order.map((page) => `p. ${page}`).join(", ")}`)
      .join(". "),
  );
</script>

<div class="lab">
  <div class="set">
    <div role="group" aria-label="Search methods">
      <span>Search by</span>
      {#each SEARCHES as { name }, i (name)}
        <!-- The only search left on stays on. -->
        <button
          data-search
          aria-pressed={enabled[i]}
          disabled={enabled[i] && ranking.active.length === 1}
          onclick={() => (enabled[i] = !enabled[i])}>{BUTTONS[i]}</button
        >
      {/each}
    </div>
    <div>
      <span>Then</span><button id="rerank" aria-pressed={rerank} onclick={() => (rerank = !rerank)}
        >Rerank</button
      >
    </div>
  </div>
  <div class="bench">
    <svg
      id="chart"
      role="img"
      aria-label={label}
      viewBox="0 0 {width} {height}"
      bind:clientWidth={null, (now) => now && (width = now)}
      bind:clientHeight={null, (now) => now && (height = now)}
    >
      {#each shown as { name, short }, i (name)}
        <text
          x={x(i)}
          y="34"
          text-anchor="middle"
          fill="var(--color-mute)"
          font-size={narrow ? 13 : 15}>{narrow && short ? short : name}</text
        >
      {/each}
      {#each lines as { page, points, d, places, on } (page)}
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions (the list beside the chart does the same from the keyboard) -->
        <g data-page={page} onclick={() => (followed = page)}>
          <title>p. {page}, {TITLES[page]}: {places}</title>
          <path {d} fill="none" stroke="transparent" stroke-width="22" />
          <path {d} fill="none" stroke={on ? "var(--color-bright)" : "var(--color-dim)"} stroke-width={on ? 3 : 2} />
          {#each points as [px, py], i (i)}
            <circle
              cx={px}
              cy={py}
              r={on ? 19 : 16}
              fill={on ? "var(--color-ink)" : "var(--color-raise)"}
              stroke={on ? "var(--color-panel)" : "var(--color-dim)"}
              stroke-width={on ? 3 : 1.5}
            /><text
              x={px}
              y={py + 5}
              text-anchor="middle"
              font-size="14"
              font-weight={on ? 600 : 500}
              fill={on ? "var(--color-on-light)" : "var(--color-mute)"}>{page}</text
            >
          {/each}
        </g>
      {/each}
    </svg>
    <div class="read">
      <h3 id="won" aria-live="polite">{headline(ranking)}</h3>
      <p id="why">{explain(ranking)}</p>
      <ol id="order" class={[!rerank && "sums"]}>
        {#each ranking.final as page, i (page)}
          <li>
            <button
              aria-pressed={page === followed}
              data-page={page}
              onclick={() => (followed = page)}
              ><span>{i + 1}</span><span>{TITLES[page]}, p.&nbsp;{page}</span><span
                >{worth(ranking, page)}</span
              ></button
            >
          </li>
        {/each}
      </ol>
      <small class="text-mute">Select a page to follow it.</small>
    </div>
  </div>
</div>

<style>
  .bench {
    display: grid;
    grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  }
  svg {
    display: block;
    width: 100%;
    height: 430px;
    font-family: var(--font-sans);
  }
  g {
    cursor: pointer;
  }
  .read {
    border-left: 1px solid var(--color-line);
    padding: clamp(18px, 2.2vw, 28px);
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    margin-inline: -10px;
  }
  li button {
    width: 100%;
    justify-content: flex-start;
    border: 0;
    border-radius: 8px;
    min-height: 40px;
    padding: 7px 10px;
    font-weight: 400;
    color: var(--color-mute);
    background: none;
    text-align: left;
  }
  li button:hover {
    background: var(--color-raise);
  }
  li button[aria-pressed="true"] {
    background: var(--color-raise);
    color: var(--color-ink);
    font-weight: 560;
  }
  li span:nth-child(1) {
    width: 1.6em;
  }
  li span:nth-child(2) {
    flex: 1;
  }
  li span:nth-child(3) {
    font-variant-numeric: tabular-nums;
    font-size: 14px;
    white-space: nowrap;
  }
  .read p {
    font-size: 16px;
    min-height: 6.2em;
  }
  @media (max-width: 900px) {
    .bench {
      grid-template-columns: minmax(0, 1fr);
    }
    .read {
      border-left: 0;
      border-top: 1px solid var(--color-line);
    }
    .read p {
      min-height: 0;
    }
    svg {
      height: 380px;
    }
  }
  @media (max-width: 480px) {
    /* A sum is too long for the title's line. It goes below, in line with the title. */
    .sums button {
      flex-wrap: wrap;
      row-gap: 4px;
    }
    .sums span:nth-child(3) {
      flex-basis: 100%;
      padding-left: calc(1.6 * 15px + 8px);
      white-space: normal;
    }
  }
</style>
