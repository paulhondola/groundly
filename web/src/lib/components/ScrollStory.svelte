<!-- Scrolling morphs one swarm from each object to the next, behind the steps that are its children. -->
<script lang="ts">
  import { untrack, type Snippet } from "svelte";
  import { prefersReducedMotion } from "svelte/motion";

  import SwarmCanvas from "#lib/components/SwarmCanvas.svelte";
  import { chase, storyAt } from "#lib/story.ts";
  import type { SwarmObject } from "#lib/swarm/dots.ts";
  import { drop, keep, take } from "#lib/swarm/handover.ts";
  import type { Swarm } from "#lib/swarm/swarm.ts";

  type Props = {
    objects: readonly SwarmObject[];
    paused: boolean; // bindable: a page binds one to all its stories, so they pause together
    id?: string;
    children: Snippet;
  };

  let { objects, paused = $bindable(), id, children }: Props = $props();

  const wide = () => innerWidth > 900;
  // There is no window while the page is pre-rendered.
  const enough = () => (globalThis.innerWidth > 900 ? 3000 : 2200);
  const count = enough(); // decided once
  const view = () =>
    wide() ? { x: 0.73, y: 0.52, w: 0.245, h: 0.36 } : { x: 0.5, y: 0.325, w: 0.44, h: 0.172 };

  let story: HTMLDivElement;
  let stage: HTMLDivElement;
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

  /** Whether the middle of the shape is in the window. With only an edge of the story there, the dots are not. */
  function onScreen() {
    const { top, height } = stage.getBoundingClientRect();
    const middle = top + height * view().y;
    return middle > 0 && middle < innerHeight;
  }

  // Before the first picture: the dots come from the page before, or from a scatter.
  $effect(() => {
    if (swarm) untrack(() => onScreen() && swarm!.arrive(take(count)));
  });

  /** The next page counts its dots by the width now. If that makes another number, it can't use these. */
  function leave() {
    const spots = count === enough() && onScreen() && swarm?.where();
    if (spots) keep(spots);
  }

  /** Back can bring this page from memory. The dots it saved on leaving are then old, so they are dropped. */
  function comeBack(event: PageTransitionEvent) {
    if (event.persisted) drop();
  }
</script>

<svelte:window onscroll={follow} onresize={follow} onpagehide={leave} onpageshow={comeBack} />

<div class="story" {id} bind:this={story}>
  <div class="track">
    <div class="stage" bind:this={stage}>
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

<style src="./ScrollStory.css"></style>
