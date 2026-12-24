<!-- The catalogue of swarm objects, for us. No page links to it. -->
<script lang="ts">
  import { prefersReducedMotion } from "svelte/motion";

  import SwarmCanvas from "#lib/components/SwarmCanvas.svelte";
  import { AGENTS, OBJECTS } from "#lib/swarm/catalogue.ts";
  import type { AgentId } from "#lib/swarm/dots.ts";
  import type { Swarm } from "#lib/swarm/swarm.ts";

  const AGENT_LIST = Object.entries(AGENTS) as [AgentId, string][];

  const BUTTON =
    "min-h-11 cursor-pointer rounded-[9px] border border-edge bg-transparent px-[14px] py-[9px] font-sans text-[14px]/[1.2] font-medium text-inherit [&:hover]:border-ink aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-on-light focus-visible:outline-2 focus-visible:outline-offset-3 focus-visible:outline-bright focus-visible:outline-solid";
  const HEADING = "m-0 font-[560] leading-[1.1] tracking-[-0.03em] text-balance";

  let id = $state("orb");
  let agent = $state<AgentId>("terminal");
  let paused = $state(false);
  let stage = $state<Swarm>();
  const object = $derived(OBJECTS[id]);

  $effect(() => {
    paused = prefersReducedMotion.current;
  });

  // A change of state is shown by the canvas itself. Pressing what is already pressed plays it again.
  function pickObject(next: string) {
    if (next === id) stage?.show(object, agent);
    else id = next;
  }

  function pickAgent(next: AgentId) {
    if (next === agent) stage?.show(object, agent);
    else agent = next;
  }
</script>

<svelte:head>
  <title>Groundly swarm objects</title>
  <meta name="robots" content="noindex" />
</svelte:head>

<!-- A plain page: this covers the grain. -->
<div class="min-h-dvh bg-bg subpixel-antialiased">
  <main
    class="m-auto max-w-[1320px] py-[clamp(24px,4vw,48px)] pr-[max(4vw,16px,env(safe-area-inset-right,0px))] pl-[max(4vw,16px,env(safe-area-inset-left,0px))]"
  >
    <div class="mb-5 flex flex-wrap items-center justify-between gap-4">
      <h1 class="{HEADING} text-[length:clamp(30px,3.6vw,44px)]">What the dots can become</h1>
      <button type="button" id="pause" class={BUTTON} onclick={() => (paused = !paused)}>
        {paused ? "Play motion" : "Pause motion"}
      </button>
    </div>
    <SwarmCanvas
      id="stage"
      class="block h-[clamp(320px,56vh,600px)] w-full [@media(max-width:760px)]:h-[320px]"
      {object}
      agent={object.agent ? agent : undefined}
      label="Dots forming: {object.name}"
      {paused}
      bind:swarm={stage}
    />
    <div
      class="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1.5 border-t border-line pt-4 pb-5"
    >
      <h2 id="name" class="{HEADING} text-[20px]">{object.action}: {object.name.toLowerCase()}</h2>
      <code id="says" class="font-mono text-[14px]/[1.5] text-soft [overflow-wrap:anywhere]">
        {object.says}
      </code>
    </div>
    <div id="pick" class="flex flex-wrap items-center gap-2" role="group" aria-label="Object">
      {#each Object.entries(OBJECTS) as [name, each] (name)}
        <button type="button" class={BUTTON} aria-pressed={name === id} onclick={() => pickObject(name)}>
          {each.name}
        </button>
      {/each}
    </div>
    {#if object.agent}
      <div class="mt-5 flex flex-wrap items-center gap-2" role="group" aria-labelledby="drawn">
        <span id="drawn" class="mr-1 text-[14px]/[1.2] text-mute">Agent drawn as</span>
        {#each AGENT_LIST as [kind, name] (kind)}
          <button type="button" class={BUTTON} aria-pressed={kind === agent} onclick={() => pickAgent(kind)}>
            {name}
          </button>
        {/each}
      </div>
    {/if}
  </main>
</div>
