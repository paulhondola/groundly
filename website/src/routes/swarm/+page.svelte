<!-- The catalogue of swarm objects, for us. No page links to it. -->
<script lang="ts">
  import { onMount } from "svelte";

  import SwarmCanvas from "#lib/components/SwarmCanvas.svelte";
  import { AGENTS, OBJECTS } from "#lib/swarm/catalogue.ts";
  import type { AgentId } from "#lib/swarm/dots.ts";
  import type { Swarm } from "#lib/swarm/swarm.ts";

  const SECTIONS = [
    {
      title: "Run the agent: the play button",
      figures: [
        {
          id: "agent-play",
          label: "A play button in front of a terminal that fills with lines",
          title: "Play button",
          text: "The one we’re using. The button is pressed, then the agent’s terminal writes line by line. It’s the same terminal the plug connects to, now at work.",
        },
        {
          id: "agent-talk",
          label: "Two speech bubbles, one holding the orb and one holding a prompt with typing dots",
          title: "Speech bubbles, not used",
          text: "The orb asks and the agent answers. The quickest to recognise, but it suggests a chat window.",
        },
      ],
    },
    {
      title: "Study from a phone: the phone and orb",
      figures: [
        {
          id: "phone-link",
          label: "Ripples from the orb reach a phone showing a question, and answers travel back",
          title: "Phone and orb",
          text: "The one we’re using. The course stays on your computer and reaches the phone. Each answer travels back to be saved.",
        },
        {
          id: "phone-screen",
          label: "A phone with the orb and four answers on its screen",
          title: "Phone, not used",
          text: "One large, simple shape that stays clear at small sizes. It doesn’t show where the answers go.",
        },
      ],
    },
    {
      title: "Share a course: one book, many",
      figures: [
        {
          id: "share-copies",
          label: "Pages streaming from one large book to three small ones",
          title: "One book, many",
          text: "The one we’re using. One student indexes the course and classmates import it. The book is the same one from the Index scene.",
        },
        {
          id: "share-plane",
          label: "A paper plane folded from a ruled page, with a dotted trail",
          title: "Paper plane, not used",
          text: "A page folded and sent. Lively and instantly read as “send”, though it says nothing about what arrives.",
        },
      ],
    },
    {
      title: "Connect: the plug",
      agents: true,
      figures: [
        {
          id: "connect-plug",
          label: "A plug sliding towards a socket on the orb",
          title: "Plug",
          text: "The one we’re using. The plug slides into its socket, then passages run out along the cable and questions run back.",
        },
        {
          id: "connect-bridge",
          label: "Two bodies joined by two streams of dots",
          title: "Bridge, not used",
          text: "Shows the exchange. Passages leave as small sheets, and questions come back as beads. The streams get hard to tell apart at small sizes.",
        },
      ],
    },
    {
      title: "Sandbox: the dome",
      agents: true,
      figures: [
        {
          id: "sandbox-dome",
          label: "An agent under a glass dome with one lit door",
          title: "Dome",
          text: "The one we’re using. It echoes the orb’s shape, and the same plug’s cable comes in through the only door.",
        },
        {
          id: "sandbox-box",
          label: "An agent inside a box with one lit door",
          title: "Box, not used",
          text: "Reads as containment. The door is the only bright opening, and stray dots bounce back off the walls.",
        },
      ],
    },
  ];
  const AGENT_LIST = Object.entries(AGENTS) as [AgentId, string][];

  const BUTTON =
    "min-h-11 cursor-pointer rounded-[9px] border border-[#3a424e] bg-transparent px-[14px] py-[9px] font-sans text-[14px]/[1.2] font-medium text-inherit [&:hover]:border-ink aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-[#101318] focus-visible:outline-2 focus-visible:outline-offset-3 focus-visible:outline-[#fff] focus-visible:outline-solid";
  const HEADING = "m-0 font-[560] leading-[1.1] tracking-[-0.03em] text-balance";
  const TOP = "mb-5 flex flex-wrap items-center justify-between gap-4";

  let id = $state("orb");
  let agent = $state<AgentId>("terminal");
  let paused = $state(false);
  let stage = $state<Swarm>();
  const pairs = $state<Record<string, Swarm>>({});
  const object = $derived(OBJECTS[id]);

  onMount(() => {
    paused = matchMedia("(prefers-reduced-motion: reduce)").matches;
  });

  // A change of state is shown by the canvas itself. Pressing what is already pressed plays it again.
  function pickObject(next: string) {
    if (next === id) stage?.show(object, agent);
    else id = next;
  }

  function pickAgent(next: AgentId) {
    if (next !== agent) {
      agent = next;
      return;
    }
    for (const [name, swarm] of Object.entries(pairs)) swarm.show(OBJECTS[name], agent);
    if (object.agent) stage?.show(object, agent);
  }
</script>

<svelte:head>
  <title>Groundly swarm objects</title>
  <meta name="robots" content="noindex" />
</svelte:head>

<main
  class="m-auto max-w-[1320px] py-[clamp(24px,4vw,48px)] pr-[max(4vw,16px,env(safe-area-inset-right,0px))] pl-[max(4vw,16px,env(safe-area-inset-left,0px))]"
>
  <div class={TOP}>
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
    class="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1.5 border-t border-[#272e38] pt-4 pb-5"
  >
    <h3 id="name" class="{HEADING} text-[20px]">{object.action}: {object.name.toLowerCase()}</h3>
    <code id="says" class="font-mono text-[14px]/[1.5] text-[#c3cad3] [overflow-wrap:anywhere]">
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

  {#each SECTIONS as section (section.title)}
    <section class="pt-[clamp(48px,6vw,84px)]">
      <div class={TOP}>
        <h2 class="{HEADING} text-[length:clamp(26px,2.8vw,36px)]">{section.title}</h2>
        {#if section.agents}
          <div class="flex flex-wrap items-center gap-2" role="group" aria-label="Agent drawn as">
            {#each AGENT_LIST as [kind, name] (kind)}
              <button
                type="button"
                class={BUTTON}
                aria-pressed={kind === agent}
                onclick={() => pickAgent(kind)}
              >
                {name}
              </button>
            {/each}
          </div>
        {/if}
      </div>
      <div
        class="grid grid-cols-2 gap-[clamp(16px,2vw,28px)] [@media(max-width:760px)]:grid-cols-[minmax(0,1fr)]"
      >
        {#each section.figures as figure (figure.id)}
          <figure class="m-0 overflow-hidden rounded-2xl border border-[#272e38] bg-[#0f1216]">
            <SwarmCanvas
              class="block h-[clamp(260px,30vw,400px)] w-full [@media(max-width:760px)]:h-[240px]"
              object={OBJECTS[figure.id]}
              {agent}
              count={2000}
              label={figure.label}
              {paused}
              bind:swarm={pairs[figure.id]}
            />
            <figcaption class="border-t border-[#272e38] px-[clamp(16px,2vw,26px)] pt-5 pb-6">
              <h3 class="{HEADING} text-[20px]">{figure.title}</h3>
              <p class="mx-0 mt-2 mb-0 max-w-[64ch] text-wrap text-mute">{figure.text}</p>
            </figcaption>
          </figure>
        {/each}
      </div>
    </section>
  {/each}
</main>

<style>
  /* The catalogue has its own plain page: no grain, smaller type. */
  :global(body) {
    background: var(--color-bg);
    font: 16px/1.55 var(--font-sans);
    -webkit-font-smoothing: auto;
  }
  :global(*) {
    box-sizing: border-box;
    min-width: 0;
  }
</style>
