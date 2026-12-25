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

<style src="./OcrDemo.css"></style>
