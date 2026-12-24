<!-- A canvas stays in place while scrolling plays its scene, with one line of text at a time.
     With reduced motion, no scripts, or a screen too low or narrow for the drawing, nothing is
     pinned: one still drawing, and every line is listed. -->
<script lang="ts">
  import { untrack } from "svelte";
  import { prefersReducedMotion } from "svelte/motion";

  import { clamp } from "#lib/maths.ts";
  import { beatAt, type Scene } from "#lib/scene.ts";
  import { colour } from "#lib/theme.ts";

  type Props = {
    id: string;
    title: string;
    label: string; // says what the canvas draws
    scene: Scene;
    tall: number; // height in vh above 900 px wide
    narrow: number; // height in vh at most 900 px wide
    basis: number; // the canvas's preferred height in px
  };

  let { id, title, label, scene, tall, narrow, basis }: Props = $props();

  let section: HTMLElement;
  let pin: HTMLElement;
  // Only the line's place in the list is state: time and frames stay out of it.
  let said = $state(0);
  // Asks for a paint in the next frame, once the canvas is there.
  let repaint: (() => void) | undefined;

  function attach(canvas: HTMLCanvasElement) {
    return untrack(() => {
      const c = canvas.getContext("2d")!;
      const [ink, bg] = [colour("ink"), colour("bg")];
      let frame = 0;
      let gone = false;

      function paint() {
        if (gone) return;
        const scrolled = -section.getBoundingClientRect().top / (section.offsetHeight - innerHeight);
        // The media query below decides whether the scene is pinned; asking the pin keeps it the only one.
        const pinned = getComputedStyle(pin).position === "sticky";
        const t = pinned ? clamp(scrolled) : scene.still;
        said = beatAt(scene.beats, t);
        const W = canvas.clientWidth;
        const H = canvas.clientHeight;
        if (!W || !H) return;
        const scale = Math.min(2, devicePixelRatio || 1);
        if (canvas.width !== Math.round(W * scale) || canvas.height !== Math.round(H * scale)) {
          canvas.width = Math.round(W * scale);
          canvas.height = Math.round(H * scale);
        }
        c.setTransform(scale, 0, 0, scale, 0, 0);
        c.clearRect(0, 0, W, H);
        c.fillStyle = c.strokeStyle = ink;
        scene.draw({ c, W, H, small: W < 700, t, ink, bg });
      }

      repaint = () => {
        frame ||= requestAnimationFrame(() => {
          frame = 0;
          const { top, bottom } = section.getBoundingClientRect();
          if (bottom > -50 && top < innerHeight + 50) paint();
        });
      };
      const sizes = new ResizeObserver(paint);
      sizes.observe(canvas);
      document.fonts.ready.then(paint);

      return () => {
        gone = true;
        sizes.disconnect();
        cancelAnimationFrame(frame);
      };
    });
  }

  // Turning reduced motion on or off changes the layout, but not always the canvas's size.
  $effect(() => {
    void prefersReducedMotion.current;
    repaint?.();
  });
</script>

<svelte:window onscroll={() => repaint?.()} />

<section
  class="rewind"
  {id}
  bind:this={section}
  style="--tall: {tall}vh; --narrow: {narrow}vh; --basis: {basis}px"
>
  <div class="pin" bind:this={pin}>
    <div class="in w-full">
      <h2>
        {title}
      </h2>
    </div>
    <!-- svelte-ignore a11y_no_interactive_element_to_noninteractive_role (the drawing is a picture to a screen reader) -->
    <canvas role="img" aria-label={label} {@attach attach}></canvas>
    <div class="in say">
      <p class="beat">{scene.beats[said][1]}</p>
      <ol class="beats">
        {#each scene.beats as [, line] (line)}
          <li>{line}</li>
        {/each}
      </ol>
      <p class="way">
        <span aria-hidden="true">{said + 1} of {scene.beats.length}</span>
        <a href="#{id}-end">Skip <span class="sr-only">the scene “{title}”</span></a>
      </p>
    </div>
  </div>
  <div class="end" id="{id}-end"></div>
</section>

<style src="./PinnedScene.css"></style>
