<!-- A canvas stays in place while scrolling plays its scene, with one line of text at a time.
     With reduced motion, no scripts, or a screen too low or narrow for the drawing, nothing is
     pinned: one still drawing, and every line is listed. -->
<script lang="ts">
  import { untrack } from "svelte";
  import { prefersReducedMotion } from "svelte/motion";

  import { clamp } from "#lib/maths.ts";
  import { beatAt, type Scene } from "#lib/scene.ts";

  type Props = {
    id: string;
    title: string;
    label: string; // says what the canvas draws
    planned?: boolean; // whether Groundly can't do what the scene shows yet
    scene: Scene;
    tall: number; // height in vh above 900 px wide
    narrow: number; // height in vh at most 900 px wide
    basis: number; // the canvas's preferred height in px
  };

  let { id, title, label, planned, scene, tall, narrow, basis }: Props = $props();

  let section: HTMLElement;
  let pin: HTMLElement;
  // Only the line's place in the list is state: time and frames stay out of it.
  let said = $state(0);
  // Asks for a paint in the next frame, once the canvas is there.
  let repaint: (() => void) | undefined;

  function attach(canvas: HTMLCanvasElement) {
    return untrack(() => {
      const c = canvas.getContext("2d")!;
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
        c.fillStyle = c.strokeStyle = "#e7eaee";
        scene.draw({ c, W, H, small: W < 700, t });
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
        {#if planned}<i class="planned align-middle">Planned</i>{/if}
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

<style>
  .rewind {
    height: var(--tall);
    position: relative;
    scroll-margin-top: -84px; /* Undoes the page's scroll padding: the pin leaves room for the top bar itself. */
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
  .say {
    width: 100%;
    display: grid;
    grid-template-columns: 1fr auto;
    column-gap: 40px;
  }
  .beat,
  .beats {
    grid-area: 1 / 1;
    font-size: clamp(20px, 2.1vw, 29px);
    line-height: 1.35;
    font-weight: 500;
    letter-spacing: -0.02em;
    max-width: 36em;
  }
  /* Out of sight, the whole list lies behind the line shown. It keeps room for the longest line, so
     the canvas never changes size, and gives a screen reader every line. */
  .beats {
    display: grid;
    margin: 0;
    padding: 0;
    opacity: 0;
    pointer-events: none;
    user-select: none;
  }
  .beats li {
    grid-area: 1 / 1;
  }
  .way {
    max-width: none;
    display: flex;
    align-items: baseline;
    gap: 16px;
    color: var(--color-mute);
    font-variant-numeric: tabular-nums;
  }
  /* A thumb's size, without moving anything. */
  .way a {
    padding: 12px;
    margin: -12px;
  }
  .end {
    position: absolute;
    bottom: 0;
  }
  @media (max-width: 900px) {
    .rewind {
      height: var(--narrow);
    }
    .pin {
      padding-block: 74px 10px;
    }
    /* A low screen spends its height on the drawing. svh, unlike a height query, stays the same when
       a phone's toolbar hides. */
    h2 {
      font-size: clamp(24px, 4.2svh, 30px);
    }
    .say {
      grid-template-columns: 1fr;
    }
    .beat,
    .beats {
      grid-row: 2;
      font-size: clamp(17px, 3.2svh, 20px);
    }
    .way {
      grid-row: 1;
      justify-content: space-between;
    }
    /* The line starts right below, so the link grows upwards only. */
    .way a {
      padding-block: 20px 4px;
      margin-block: -20px -4px;
    }
  }
  /* A phone must not cross these limits when its toolbar hides or shows, which would throw a visitor
     in the middle of a scene several screens along the page. The limits lie above the phones held
     sideways and below the ones held upright (512 px on a 640 px screen with navigation keys). A
     toolbar never changes the width. */
  @media (prefers-reduced-motion: reduce), (scripting: none), (max-height: 500px),
    (max-height: 540px) and (orientation: landscape), (max-width: 340px) {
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
    .beat,
    .way {
      display: none;
    }
    .beats {
      opacity: 1;
      pointer-events: auto;
      user-select: auto;
      font-size: inherit;
      line-height: inherit;
      font-weight: inherit;
      letter-spacing: inherit;
      max-width: none;
      margin-block: 1em;
      padding-left: 2em;
      color: var(--color-mute);
      gap: 6px;
    }
    .beats li {
      grid-area: auto;
    }
  }
  @media (scripting: none) {
    canvas {
      display: none;
    }
  }
</style>
