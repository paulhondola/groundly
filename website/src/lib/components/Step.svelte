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
  /* A page's title keeps the size of the dune class. */
  .step :global(h2:not(.dune)) {
    font-size: clamp(32px, 4vw, 54px);
  }
  .step :global(.row) {
    margin-top: 30px;
  }
  @media (max-width: 900px) {
    .step {
      align-items: flex-end;
    }
    .copy {
      width: auto;
      max-width: 600px;
    }
  }
  @media (max-height: 620px) and (min-width: 901px) {
    .step :global(:is(h1, h2):not(.dune)) {
      font-size: 34px;
    }
  }
</style>
