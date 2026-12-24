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
      <p class="mt-[22px]">
        This site describes version 2, which is still in development. These commands install version
        1.9. It already has some of the parts marked Planned, copies your files into its own folder,
        and its courses won’t carry over to version 2.
      </p>
      <p class="mt-[22px]">
        You need a terminal, <a href="https://docs.astral.sh/uv/">uv</a>, which installs Python
        programs, and an AI agent such as Claude Code or Codex. The connect command shown is for
        Claude Code. The first index downloads about 2.7 GB of models, and the first search another 2.3
        GB.
      </p>
    </div>
    <div>
      <Commands />
      <p class="mt-[22px]">
        Change two parts of the third command: <code class="whitespace-nowrap">my-course</code> is
        what you call the course from then on, in letters without accents, digits, <code>-</code> and
        <code>_</code>, and <code>~/path/to/folder</code> is where its files are.
      </p>
      <p class="mt-[14px]">
        Then, in your agent, say <code class="whitespace-nowrap">“map my-course”</code>. Once the map
        is stored, ask for questions on a topic. Take the test at
        <code>http://127.0.0.1:8765/</code>, the address <code>groundly start</code> prints.
      </p>
      <p class="mt-[14px]">
        Stuck? <a href="https://github.com/paulhondola/groundly/issues">Ask on GitHub</a>.
      </p>
    </div>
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
