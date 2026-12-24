<!-- One practice question, the topic's mastery and the slide that answers it. -->
<script lang="ts">
  import { tick } from "svelte";

  import SwarmCanvas from "#lib/components/SwarmCanvas.svelte";
  import { check } from "#lib/swarm/objects/check.ts";
  import { question as questionMark } from "#lib/swarm/objects/question.ts";

  import { isMastered, isRight, masteryLine, PAST, QUESTIONS } from "./practice.ts";
  import Slide from "./Slide.svelte";

  let { paused }: { paused: boolean } = $props();

  const badge = () => ({ x: 0.5, y: 0.5, w: 0.44, h: 0.42 });

  let current = $state(0);
  let submitted = $state(false);
  // What the visitor has entered, one per type of question.
  let picked = $state<number>();
  let picks = $state<number[]>([]);
  let written = $state("");
  let verdict = $state("");
  let detail = $state("");
  let last = $state<boolean>(); // the visitor's latest choice, the only one that counts
  let field: HTMLFieldSetElement;
  let say: HTMLParagraphElement;

  const question = $derived(QUESTIONS[current]);
  const chosen = $derived(
    question.type === "checkbox" ? picks : picked === undefined ? [] : [picked],
  );
  const given = $derived(question.type === "written" ? !!written.trim() : chosen.length > 0);
  const answers = $derived(last === undefined ? PAST : [...PAST.slice(1), last]);
  const mastered = $derived(isMastered(answers));
  const correct = $derived(answers.filter(Boolean).length);
  const marked = (i: number) =>
    submitted && question.type !== "written" && question.right.includes(i);

  function ask(index: number) {
    current = index;
    submitted = false;
    picked = undefined;
    picks = [];
    written = verdict = detail = "";
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (submitted) {
      ask(current);
      await tick(); // the fieldset is disabled until now
      field.querySelector<HTMLElement>("input, textarea")!.focus({ preventScroll: true });
      field.querySelector("legend")!.scrollIntoView({ block: "nearest" });
      return;
    }
    if (question.type === "written") {
      verdict = "Waiting for your agent’s review.";
      detail = `It won’t count towards mastery until then. Reference answer: ${question.why}`;
    } else {
      const right = isRight(question, chosen);
      last = right;
      verdict = right ? "✓ Correct." : "✕ Not quite.";
      detail = question.why;
    }
    submitted = true;
    await tick(); // the verdict is empty until now
    say.scrollIntoView({ block: "nearest" });
  }
</script>

<div class="ask">
  <div>
    <div class="tabs" id="tabs" role="group" aria-label="Question type">
      {#each QUESTIONS as { tab }, i (tab)}
        <button type="button" aria-pressed={i === current} onclick={() => ask(i)}>{tab}</button>
      {/each}
    </div>
    <form id="form" onsubmit={submit}>
      <fieldset id="field" disabled={submitted} bind:this={field}>
        <legend
          >{#each question.text as part, i (i)}{#if typeof part === "string"}{part}{:else}<code
                >{part.code}</code
              >{/if}{/each}</legend
        >
        {#if question.type === "written"}
          <textarea
            id="written"
            name="answer"
            aria-label="Your answer"
            placeholder="Explain it in your own words"
            bind:value={written}></textarea>
        {:else}
          {#key current}
            {#each question.options as option, i (option)}
              <label class={["opt", marked(i) && "right"]} for="o{i}">
                {#if question.type === "radio"}
                  <input id="o{i}" name="answer" type="radio" value={i} bind:group={picked} />
                {:else}
                  <input id="o{i}" name="answer" type="checkbox" value={i} bind:group={picks} />
                {/if}
                <span>{option}</span>{#if marked(i)}<span class="mk">✓ Right answer</span>{/if}
              </label>
            {/each}
          {/key}
        {/if}
      </fieldset>
      <button class="solid mt-[24px]" id="check" type="submit" disabled={!submitted && !given}>
        {submitted ? "Try again" : "Submit answer"}
      </button>
      <noscript>
        <p class="small mt-[16px]">Answering needs JavaScript, which is turned off here.</p>
      </noscript>
    </form>
    <p class="mt-[20px] min-h-[3.2em]" id="say" role="status" bind:this={say}>
      {#if verdict}<b class="font-semibold">{verdict + " "}</b>{detail}{/if}
    </p>
  </div>
  <div class="sheet">
    <div class="wait" id="wait" hidden={submitted}>
      <p><strong>Answer first</strong>The slide this question came from opens here.</p>
    </div>
    <Slide hidden={!submitted} />
  </div>
  <div class="topic">
    <SwarmCanvas
      class="size-[104px] to-480:size-[76px]"
      id="badge"
      object={mastered ? check : questionMark}
      count={700}
      frame={badge}
      {paused}
    />
    <div>
      <h3>The schedule clause</h3>
      <div
        class="ten"
        id="ten"
        role="img"
        aria-label="Last ten answers, oldest first: {correct} correct"
      >
        {#each answers as ok, i (i)}
          <i class={[ok && "ok", last !== undefined && i === answers.length - 1 && "new"]}
            >{ok ? "✓" : "✕"}</i
          >
        {/each}
      </div>
      <p class="small text-mute" id="mastery" role="status">{masteryLine(answers)}</p>
    </div>
  </div>
</div>

<style>
  .ask {
    display: grid;
    grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
    /* The last row takes what a tall slide needs, so mastery stays right under the verdict. */
    grid-template-rows: auto 1fr;
    column-gap: clamp(28px, 5vw, 80px);
    align-items: start;
    margin-top: clamp(32px, 4vw, 56px);
  }
  #say {
    scroll-margin-bottom: 24px;
  }
  .tabs {
    display: flex;
    gap: 22px;
    border-bottom: 1px solid var(--color-line);
    margin-bottom: 26px;
  }
  .tabs button {
    border: 0;
    border-radius: 0;
    padding: 10px 0;
    color: var(--color-mute);
    background: none;
    border-bottom: 2px solid transparent;
    margin-bottom: -1px;
  }
  .tabs button[aria-pressed="true"] {
    color: var(--color-ink);
    border-color: var(--color-ink);
  }
  fieldset {
    border: 0;
    padding: 0;
    margin: 0;
  }
  legend {
    padding: 0;
    font-size: clamp(21px, 2vw, 27px);
    line-height: 1.3;
    font-weight: 560;
    letter-spacing: -0.025em;
    margin-bottom: 14px;
    text-wrap: pretty;
  }
  .opt {
    display: flex;
    gap: 15px;
    align-items: center;
    border-bottom: 1px solid var(--color-line);
    padding: 15px 4px;
    cursor: pointer;
    line-height: 1.4;
    color: var(--color-soft);
  }
  .opt span:first-of-type {
    flex: 1;
  }
  .opt:hover {
    color: var(--color-bright);
  }
  .opt input {
    appearance: none;
    flex: none;
    width: 22px;
    height: 22px;
    border: 1.5px solid var(--color-field);
    border-radius: 50%;
    margin: 0;
    cursor: pointer;
    background: var(--color-bg);
  }
  .opt input[type="checkbox"] {
    border-radius: 6px;
  }
  .opt input:checked {
    border: 6px solid var(--color-ink);
  }
  .opt:has(:checked) {
    color: var(--color-bright);
  }
  .opt.right {
    color: var(--color-bright);
    font-weight: 560;
  }
  .opt:has(:focus-visible) {
    outline: 2px solid var(--color-bright);
    outline-offset: 2px;
    border-radius: 6px;
  }
  .opt input:focus-visible {
    outline: 0;
  }
  .mk {
    font-size: 14px;
    font-weight: 560;
    text-align: right;
    white-space: nowrap;
  }
  fieldset:disabled .opt {
    cursor: default;
  }
  textarea {
    width: 100%;
    min-height: 140px;
    background: var(--color-bg);
    border: 1px solid var(--color-field);
    border-radius: 11px;
    color: var(--color-ink);
    font: 16px/1.5 var(--font-sans);
    padding: 14px 16px;
    resize: vertical;
  }
  textarea::placeholder {
    color: var(--color-mute);
    opacity: 1;
  }
  .topic {
    display: grid;
    grid-template-columns: 104px minmax(0, 1fr);
    gap: 20px;
    align-items: center;
    border-top: 1px solid var(--color-line);
    margin-top: 24px;
    padding-top: 22px;
  }
  .ten {
    display: grid;
    grid-template-columns: repeat(10, 1fr);
    gap: 5px;
    margin: 10px 0 8px;
    max-width: 330px;
  }
  .ten i {
    aspect-ratio: 1;
    border-radius: 5px;
    display: grid;
    place-items: center;
    font: 600 12px/1 var(--font-sans);
    border: 1.5px solid var(--color-dim);
    color: var(--color-mute);
  }
  .ten i.ok {
    background: var(--color-ink);
    border-color: var(--color-ink);
    color: var(--color-on-light);
  }
  .ten i.new {
    outline: 2px solid var(--color-bright);
    outline-offset: 2px;
  }
  .sheet {
    border-radius: 16px;
    min-height: 430px;
    display: grid;
    grid-area: 1 / 2 / span 2;
  }
  .wait {
    border: 1.5px dashed #46505d;
    border-radius: 16px;
    display: grid;
    place-items: center;
    text-align: center;
    padding: 32px;
    color: var(--color-mute);
    background: var(--color-bg);
  }
  .wait strong {
    display: block;
    color: var(--color-ink);
    font-weight: 560;
    font-size: 21px;
    letter-spacing: -0.02em;
    margin-bottom: 6px;
  }
  @media (max-width: 900px) {
    .ask {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: none;
    }
    .sheet {
      min-height: 300px;
      grid-area: auto;
      margin-top: 28px;
    }
    /* Leaves room for the top of the slide, and less on a low screen, so that the button that was
       pressed isn't pushed behind the top bar. */
    #say {
      scroll-margin-bottom: clamp(0px, 100vh - 264px, 170px);
    }
  }
  @media (max-width: 480px) {
    .tabs {
      gap: 16px;
    }
    .tabs button {
      font-size: 14px;
    }
    .topic {
      grid-template-columns: 76px minmax(0, 1fr);
      gap: 14px;
    }
  }
</style>
