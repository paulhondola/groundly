<!-- One invented slide, an engine's reading of it with one kind of mistake, and the scores. -->
<script lang="ts">
  import { marked, MISTAKES, PAGE, score } from "./ocr.ts";

  let chosen = $state(1);
  const mistake = $derived(MISTAKES[chosen]);
  const scores = $derived.by(() => {
    const { recall, precision, words, pairs } = score(PAGE, mistake.reading);
    return [
      ["Words found (recall)", recall],
      ["Words that are right (precision)", precision],
      ["Both together (word F1)", words],
      ["Word pairs in order (bigram F1)", pairs],
    ] as const;
  });
</script>

{#snippet text(of: string, other: string)}
  {#each marked(of, other) as piece, i (i)}{#if piece.missing}<mark>{piece.text}</mark
      >{:else}{piece.text}{/if}{/each}
{/snippet}

<div class="lab">
  <div class="set">
    <div role="group" aria-label="Kind of mistake" id="faults">
      {#each MISTAKES as { name }, i (name)}
        <button type="button" aria-pressed={i === chosen} onclick={() => (chosen = i)}>{name}</button
        >
      {/each}
    </div>
  </div>
  <div class="ocr">
    <div class="paper">
      <small>The page</small>
      <p id="page">{@render text(PAGE, mistake.reading)}</p>
    </div>
    <div class="got">
      <small>What the engine read</small>
      <p id="got">{@render text(mistake.reading, PAGE)}</p>
    </div>
    <div class="scores">
      <div id="scores">
        {#each scores as [name, value] (name)}
          <div class="met">
            <span>{name}</span><b>{value.toFixed(2)}</b><i style="--v: {value * 100}%"></i>
          </div>
        {/each}
      </div>
      <p id="verdict" role="status">{mistake.why}</p>
    </div>
  </div>
</div>

<style>
  .ocr {
    display: grid;
    grid-template-columns: 1fr 1fr minmax(0, 1.05fr);
  }
  .ocr > div {
    padding: clamp(18px, 2.2vw, 28px);
  }
  small {
    color: var(--color-mute);
    display: block;
    margin-bottom: 10px;
  }
  .paper {
    background: var(--color-paper);
    color: var(--color-on-light);
  }
  .paper small {
    color: var(--color-mute-on-light);
  }
  .ocr p {
    font-size: 17px;
    line-height: 1.75;
  }
  .got {
    border-right: 1px solid var(--color-line);
  }
  .paper mark {
    background: none;
    color: inherit;
    border-bottom: 2px dashed var(--color-on-light);
  }
  .got mark {
    background: var(--color-ink);
    color: var(--color-on-light);
    border-radius: 4px;
    padding: 0 0.2em;
  }
  .met {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 4px 12px;
    font-size: 15px;
    margin-bottom: 14px;
  }
  .met b {
    font-variant-numeric: tabular-nums;
    font-weight: 560;
  }
  .met i {
    grid-column: 1/-1;
    height: 6px;
    border-radius: 3px;
    background: var(--color-line);
    overflow: hidden;
  }
  .met i::before {
    content: "";
    display: block;
    height: 100%;
    width: var(--v);
    background: var(--color-ink);
  }
  .ocr .scores p {
    font-size: 15px;
    line-height: 1.55;
    min-height: 4.7em;
    padding-top: 4px;
  }
  @media (max-width: 1000px) {
    .ocr {
      grid-template-columns: 1fr 1fr;
    }
    .scores {
      grid-column: 1/-1;
      border-top: 1px solid var(--color-line);
    }
    .got {
      border: 0;
    }
  }
  @media (max-width: 600px) {
    .ocr {
      grid-template-columns: minmax(0, 1fr);
    }
  }
  @media (forced-colors: active) {
    .paper mark {
      color: CanvasText;
    }
    .got mark {
      forced-color-adjust: none;
      background: Highlight;
      color: HighlightText;
    }
    .met i {
      outline: 1px solid;
    }
    .met i::before {
      background: CanvasText;
    }
  }
</style>
