<!-- The section that closes a page. -->
<script lang="ts">
  import Commands from "./Commands.svelte";

  type Props = {
    title: readonly [string, string];
    lead: string;
    flush?: boolean; // no padding above
  };

  let { title, lead, flush = false }: Props = $props();
</script>

<section class={["band", flush && "pt-0"]} id="start">
  <div class="in start">
    <div>
      <h2 class="dune">{title[0]}<br />{title[1]}</h2>
      <p class="lead">{lead}</p>
      <p class="small mt-[22px] text-mute">
        Install <a href="https://docs.astral.sh/uv/">uv</a> first if you don’t have it. The connect
        command shown is for Claude Code.
      </p>
    </div>
    <Commands />
  </div>
</section>

<style>
  .start {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.25fr);
    gap: clamp(28px, 5vw, 80px);
    align-items: start;
  }
  @media (max-width: 900px) {
    .start {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
