<!-- A canvas stays in place while scrolling plays its scene, with one line of text at a time.
     With reduced motion, or no scripts, nothing is pinned and every line is listed. -->
<script lang="ts">
  import { untrack } from "svelte";

  import { clamp } from "#lib/maths.ts";
  import { lineAt, type Scene } from "#lib/scene.ts";

  type Props = {
    id: string;
    title: string;
    label: string; // says what the canvas draws
    planned?: string | true; // the parts of the scene Groundly doesn't have yet, or all of it
    scene: Scene;
    tall: number; // height in vh above 900 px wide
    narrow: number; // height in vh at most 900 px wide
    basis: number; // the canvas's preferred height in px
  };

  let { id, title, label, planned, scene, tall, narrow, basis }: Props = $props();

  let section: HTMLElement;
  // Only the line is state: time and frames stay out of it.
  let said = $state<string>();
  // Asks for a paint in the next frame, once the canvas is there.
  let repaint: (() => void) | undefined;

  function attach(canvas: HTMLCanvasElement) {
    return untrack(() => {
      const c = canvas.getContext("2d")!;
      let frame = 0;
      let gone = false;

      function paint() {
        const W = canvas.clientWidth;
        const H = canvas.clientHeight;
        if (gone || !W || !H) return;
        const scrolled = -section.getBoundingClientRect().top / (section.offsetHeight - innerHeight);
        const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
        const t = calm ? scene.still : clamp(scrolled);
        const scale = Math.min(2, devicePixelRatio || 1);
        if (canvas.width !== Math.round(W * scale) || canvas.height !== Math.round(H * scale)) {
          canvas.width = Math.round(W * scale);
          canvas.height = Math.round(H * scale);
        }
        c.setTransform(scale, 0, 0, scale, 0, 0);
        c.clearRect(0, 0, W, H);
        c.fillStyle = c.strokeStyle = "#e7eaee";
        scene.draw({ c, W, H, small: W < 700, t });
        said = lineAt(scene.beats, t);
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
</script>

<svelte:window onscroll={() => repaint?.()} />

<section
  class="rewind"
  {id}
  bind:this={section}
  style="--tall: {tall}vh; --narrow: {narrow}vh; --basis: {basis}px"
>
  <div class="pin">
    <div class="in w-full">
      <h2>
        {title}
        {#if planned === true}<i class="planned align-middle">Planned</i>{/if}
      </h2>
      {#if typeof planned === "string"}<p class="mt-[12px] text-mute"><i class="planned">Planned</i> {planned}</p>{/if}
    </div>
    <!-- svelte-ignore a11y_no_interactive_element_to_noninteractive_role (the drawing is a picture to a screen reader) -->
    <canvas role="img" aria-label={label} {@attach attach}></canvas>
    <div class="in w-full">
      <p class="beat">{said ?? scene.beats[0][1]}</p>
      <ol class="beats">
        {#each scene.beats as [, line] (line)}
          <li>{line}</li>
        {/each}
      </ol>
    </div>
  </div>
</section>

<style>
  .rewind {
    height: var(--tall);
    position: relative;
  }
  .pin {
    position: sticky;
    top: 0;
    height: 100vh;
    height: 100svh;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: clamp(12px, 2.4vh, 28px);
    overflow: hidden;
    padding: 84px max(5vw, 16px) 28px;
    background: radial-gradient(circle at 50% 50%, rgb(190 204 224/0.13), transparent 58%);
  }
  canvas {
    display: block;
    width: 100%;
    max-width: 1240px;
    margin-inline: auto;
    flex: 0 1 var(--basis);
    min-height: 0;
  }
  .beat {
    font-size: clamp(20px, 2.1vw, 29px);
    line-height: 1.35;
    font-weight: 500;
    letter-spacing: -0.02em;
    max-width: 36em;
    min-height: 2.7em;
  }
  .beats {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
  @media (max-width: 900px) {
    .rewind {
      height: var(--narrow);
    }
  }
  @media (prefers-reduced-motion: reduce), (scripting: none) {
    .rewind {
      height: auto;
    }
    .pin {
      position: static;
      height: auto;
    }
    canvas {
      height: 520px;
      flex: none;
    }
    .beat {
      display: none;
    }
    .beats {
      position: static;
      width: auto;
      height: auto;
      clip-path: none;
      padding-left: 1.3em;
      color: var(--color-mute);
      display: grid;
      gap: 6px;
    }
  }
  @media (scripting: none) {
    canvas {
      display: none;
    }
  }
</style>
