<!-- Each version of search: queries found in the top 8, MRR and time. -->
<script lang="ts">
  import { QUERIES, VERSIONS } from "./results.ts";

  const [LOW, HIGH] = [0.6, 0.9]; // the ends of the MRR scale
</script>

<!-- The roles are written out because browsers drop them from table parts that are laid out as a grid. -->
<!-- svelte-ignore a11y_no_redundant_roles -->
<table class="steps" id="steps" role="table">
  <thead role="rowgroup">
    <tr class="st h" role="row">
      <th role="columnheader" scope="col">Version</th>
      <th role="columnheader" scope="col">Exact page in the top 8</th>
      <th role="columnheader" scope="col">MRR</th>
      <th role="columnheader" scope="col">Median search</th>
    </tr>
  </thead>
  <tbody role="rowgroup">
    {#each VERSIONS as { name, hits, mrr, ms, note } (name)}
      <tr class={["st", note && "k"]} role="row">
        <th role="rowheader" scope="row"
          >{name}{#if note}<small>{note}</small>{/if}</th
        >
        <td class="hits" role="cell"
          ><span aria-hidden="true"
            >{#each { length: QUERIES }, i (i)}<i class={[i >= hits && "o"]}></i>{/each}</span
          ><b>{hits} of {QUERIES}</b></td
        >
        <td class="mrr" data-l="MRR" role="cell"
          ><span aria-hidden="true"><i style="left: {((mrr - LOW) / (HIGH - LOW)) * 100}%"></i></span
          ><b>{mrr.toFixed(3)}</b></td
        >
        <td data-l="Median search" role="cell">{ms} ms</td>
      </tr>
    {/each}
  </tbody>
</table>
<div class="st axis" aria-hidden="true">
  <span></span><span></span><span class="mrr"
    ><span
      ><em style="left: 0">{LOW}</em><em style="left: 50%">{(LOW + HIGH) / 2}</em><em
        style="left: 100%">{HIGH}</em
      ></span
    ></span
  ><span></span>
</div>

<style src="./Versions.css"></style>
