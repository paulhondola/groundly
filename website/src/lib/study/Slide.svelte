<!-- The slide the question came from, with twelve chunks handed to four threads. -->
<script lang="ts">
  import { assign } from "./lanes.ts";

  let { hidden }: { hidden: boolean } = $props();

  const COSTS = [5, 2, 3, 8, 2, 3, 4, 2, 3, 2, 4, 3];
  const THREADS = 4;
  const LANE = 36;
  const CHUNKS = assign(COSTS, THREADS);

  // 640 until the drawing can measure itself, so the built HTML holds it.
  let width = $state(640);
  const narrow = $derived(width < 480);
  const left = $derived(narrow ? 26 : 76);
  const unit = $derived((width - left) / 13);
</script>

<figure class="slide" id="slide" {hidden}>
  <h3>Dynamic scheduling</h3>
  <p>
    <mark>When a thread finishes its chunk, it requests the next one.</mark> With
    <b>schedule(dynamic, 4)</b> a chunk holds four iterations, so slow iterations no longer hold up
    the whole loop.
  </p>
  <svg
    id="lanes"
    role="img"
    aria-label="Twelve chunks handed to four threads. Each new chunk starts on whichever thread finishes first."
    viewBox="0 0 {width} 148"
    bind:clientWidth={null, (now) => now && (width = now)}
  >
    {#each CHUNKS as chunk, i (i)}
      {@const x = left + chunk.start * unit}
      {@const w = COSTS[i] * unit - (narrow ? 2 : 3)}
      {@const first = i < THREADS}
      <rect
        {x}
        y={6 + chunk.thread * LANE}
        width={w}
        height="28"
        rx="4"
        fill={first ? "#aeb7c3" : "var(--color-on-light)"}
      /><text
        x={x + w / 2}
        y={25 + chunk.thread * LANE}
        text-anchor="middle"
        fill={first ? "var(--color-on-light)" : "var(--color-bright)"}
        font-size="14"
        font-weight="500">{i + 1}</text
      >
    {/each}
    {#each { length: THREADS }, t (t)}
      <text x="0" y={25 + t * LANE} font-size="14" fill="var(--color-mute-on-light)"
        >{(narrow ? "T" : "Thread ") + t}</text
      >
    {/each}
  </svg>
  <small>Each block is a chunk of 4 iterations. Grey blocks go out first.</small>
  <figcaption><span>OpenMP.pdf</span><span>p. 35</span></figcaption>
</figure>

<style>
  .slide {
    margin: 0;
    background: var(--color-paper);
    color: var(--color-on-light);
    border-radius: 16px;
    padding: clamp(22px, 3vw, 40px);
    display: flex;
    flex-direction: column;
  }
  h3 {
    font-size: clamp(24px, 2.3vw, 32px);
  }
  mark {
    background: #cbd2dc;
    color: inherit;
    padding: 0.12em 0.2em;
    box-decoration-break: clone;
    -webkit-box-decoration-break: clone;
  }
  p {
    margin-top: 14px;
    font-size: 17px;
    line-height: 1.65;
  }
  svg {
    display: block;
    width: 100%;
    height: 148px;
    font-family: var(--font-sans);
    margin: 26px 0 14px;
  }
  small {
    color: var(--color-mute-on-light);
  }
  figcaption {
    margin-top: auto;
    padding-top: 22px;
    font-size: 14px;
    color: var(--color-mute-on-light);
    display: flex;
    justify-content: space-between;
  }
</style>
