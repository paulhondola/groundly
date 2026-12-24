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

<style src="./Practice.css"></style>
