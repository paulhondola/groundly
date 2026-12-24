<!-- Scrolling morphs one swarm from each object to the next, behind the steps that are its children. -->
<script lang="ts">
  import { untrack, type Snippet } from "svelte";
  import { prefersReducedMotion } from "svelte/motion";

  import SwarmCanvas from "#lib/components/SwarmCanvas.svelte";
  import { chase, storyAt } from "#lib/story.ts";
  import type { SwarmObject } from "#lib/swarm/dots.ts";
  import type { Swarm } from "#lib/swarm/swarm.ts";

  type Props = {
    objects: readonly SwarmObject[];
    paused: boolean; // bindable: a page binds one to all its stories, so they pause together
    id?: string;
    children: Snippet;
  };

  let { objects, paused = $bindable(), id, children }: Props = $props();

  const wide = () => innerWidth > 900;
  // Decided once. There is no window while the page is pre-rendered.
  const count = globalThis.innerWidth > 900 ? 3000 : 2200;
  const view = () =>
    wide() ? { x: 0.73, y: 0.52, w: 0.245, h: 0.36 } : { x: 0.5, y: 0.325, w: 0.44, h: 0.172 };

  let story: HTMLDivElement;
  let swarm = $state<Swarm>();
  let steps = 0;
  let place: number | undefined; // the story's top as the dots have it, a little behind the real one
  let last = 0;
  let frame = 0; // the pending frame while the dots catch up, or 0

  function follow() {
    if (!swarm) return;
    steps ||= story.querySelectorAll(".step").length;
    const { top } = story.getBoundingClientRect();
    const still = prefersReducedMotion.current;
    const now = performance.now();
    place =
      still || paused || place === undefined
        ? top
        : chase(place, top, frame ? now - last : 0, innerHeight);
    last = now;
    const { index, progress } = storyAt(place, story.offsetHeight, objects.length, steps, still);
    swarm.scrub(objects[index], objects[index + 1], progress, "terminal");
    cancelAnimationFrame(frame);
    frame = place === top ? 0 : requestAnimationFrame(follow);
  }

  $effect(() => () => cancelAnimationFrame(frame));

  // The first frame, once the canvas has made its swarm, and a change of the setting: nobody has scrolled.
  $effect(() => {
    void prefersReducedMotion.current;
    if (swarm) untrack(follow);
  });
</script>

<svelte:window onscroll={follow} onresize={follow} />

<div class="story" {id} bind:this={story}>
  <div class="track">
    <div class="stage">
      <SwarmCanvas
        class="relative block size-full"
        object={objects[0]}
        agent="terminal"
        {count}
        frame={view}
        {paused}
        bind:swarm
      />
    </div>
  </div>
  <!-- In a layer of its own above the steps, so that no text is ever in front of it. -->
  <div class="track front">
    <div class="stage">
      <button class="pause" type="button" onclick={() => (paused = !paused)}>
        {paused ? "Play motion" : "Pause motion"}
      </button>
    </div>
  </div>
  {@render children()}
</div>

<style>
  .story {
    position: relative;
    --x: 73%;
    --y: 52%;
    --near: 180px;
    --far: 470px;
  }
  /* The first story of a page starts under the top bar. */
  #story {
    margin-top: -65px;
  }
  .track {
    position: absolute;
    inset: 0;
    pointer-events: none;
  }
  .front {
    z-index: 1;
  }
  .stage {
    position: sticky;
    top: 0;
    height: 100vh;
    height: 100svh;
    overflow: hidden;
  }
  .track:not(.front) .stage::before {
    content: "";
    position: absolute;
    inset: 0;
    -webkit-mask: linear-gradient(transparent, #000 26%, #000 78%, transparent);
    mask: linear-gradient(transparent, #000 26%, #000 78%, transparent);
    background:
      url(/grain.png),
      radial-gradient(
        circle at var(--x) var(--y),
        color-mix(in srgb, var(--color-glow) 20%, transparent) 0,
        color-mix(in srgb, var(--color-glow) 10%, transparent) 230px,
        color-mix(in srgb, var(--color-glow) 3%, transparent) 440px,
        transparent 680px
      ),
      radial-gradient(
        circle at var(--x) var(--y),
        var(--color-bg) var(--near),
        transparent var(--far)
      );
  }
  .pause {
    position: absolute;
    right: max(5vw, 16px);
    bottom: 22px;
    pointer-events: auto;
    background: var(--color-bg);
    font-size: 14px;
    padding: 8px 14px;
  }
  @media (max-width: 900px) {
    .story {
      --x: 50%;
      --y: 32.5%;
      --near: 110px;
      --far: 280px;
    }
    .pause {
      bottom: auto;
      top: 72px;
      font-size: 12px;
      padding: 5px 10px;
    }
  }
  @media (prefers-reduced-motion: reduce), (scripting: none) {
    .pause {
      display: none;
    }
  }
</style>
