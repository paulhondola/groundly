<!-- What can be swapped in the pipeline, and how the claim about it can fail. -->
<script lang="ts">
  import { SOURCES, TIMES_NOTE } from "#lib/research/results.ts";
</script>

<section class="band pt-0">
  <div class="in">
    <h3 class="sub mt-0">What can be swapped</h3>
    <p class="text-mute">
      That will make 36 setups: 3 readings × 3 ways to split × 2 ways to combine × reranking on or
      off. Only 3 readings and 9 indexes have to be built.
    </p>
    <table class="stack">
      <thead>
        <tr>
          <th>Stage</th>
          <th>Today</th>
          <th>Compared with</th>
          <th>What runs again</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Read</td>
          <td data-l="Today">Docling with RapidOCR</td>
          <td data-l="Against"><span><i class="planned">Planned</i> Granite-Docling, MinerU2.5</span></td>
          <td data-l="Runs again">Everything</td>
        </tr>
        <tr>
          <td>Split</td>
          <td data-l="Today">By structure</td>
          <td data-l="Against"><span>Fixed size. <i class="planned">Planned</i> Where the topic changes</span></td>
          <td data-l="Runs again">Splitting and indexing</td>
        </tr>
        <tr>
          <td>Combine</td>
          <td data-l="Today">Reciprocal rank fusion (RRF)</td>
          <td data-l="Against"><span><i class="planned">Planned</i> A second method</span></td>
          <td data-l="Runs again">Nothing</td>
        </tr>
        <tr>
          <td>Rerank</td>
          <td data-l="Today">On</td>
          <td data-l="Against">Off</td>
          <td data-l="Runs again">Nothing</td>
        </tr>
      </tbody>
    </table>
    <div class="fail">
      <h3>How the claim can fail</h3>
      <p>
        Every new engine or method is added as its own change, and each file it touches is counted.
        If Groundly’s core or the shared pipeline has to change to fit it, the claim fails.
      </p>
    </div>
    <p class="src">
      {TIMES_NOTE}
      <a
        href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/superpowers/specs/2026-12-14-v2-phase-5-extension-proofs-design.md"
        >Extension plan</a
      >
      &nbsp;
      <a href={SOURCES.phase5a.href}>Pipeline measurements</a>
    </p>
  </div>
</section>

<style src="./Swap.css"></style>
