<!-- One screen of a scroll story. -->
<script lang="ts">
  import type { Snippet } from "svelte";

  type Props = { id?: string; children: Snippet };

  let { id, children }: Props = $props();
</script>

<section class="step band to-900:pb-[clamp(40px,8svh,80px)]" {id}>
  <div class="in">
    <div class="copy">
      {@render children()}
    </div>
  </div>
</section>

<style>
  .step {
    position: relative;
    pointer-events: none;
    min-height: 100vh;
    min-height: 100svh;
    display: flex;
    align-items: center;
  }
  .step > .in {
    width: 100%;
  }
  .copy {
    width: min(42%, 540px);
    pointer-events: auto;
  }
  .step :global(.row) {
    margin-top: 30px;
  }
  @media (max-width: 900px) {
    .step {
      align-items: flex-end;
      padding-top: 128px; /* A heading that starts this high is clear of the top bar and Pause. */
    }
    /* The text scrolls over the dots here, so it brings the page's colour with it, from edge to edge. */
    .step > .in {
      position: relative;
      isolation: isolate;
    }
    .step > .in::before {
      content: "";
      position: absolute;
      z-index: -1;
      inset: -56px calc(50% - 50vw) -40px;
      background: linear-gradient(
        transparent,
        var(--color-bg) 56px calc(100% - 40px),
        transparent
      );
    }
    .copy {
      width: auto;
      max-width: 600px;
    }
    @media (forced-colors: active) {
      .step > .in::before {
        background: Canvas;
      }
    }
  }
  @media (max-height: 620px) and (min-width: 901px) {
    .step :global(:is(h1, h2):not(.dune)) {
      font-size: 34px;
    }
  }
</style>
