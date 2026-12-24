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

<style>
  .steps {
    display: block;
    font-size: inherit;
    margin-top: clamp(28px, 3.4vw, 44px);
  }
  thead,
  tbody {
    display: block;
  }
  th,
  td {
    border: 0;
    padding: 0;
    color: inherit;
    font-size: inherit;
    font-weight: inherit;
  }
  .st {
    display: grid;
    grid-template-columns: minmax(0, 210px) minmax(0, 1.7fr) minmax(0, 1fr) 110px;
    gap: 28px;
    align-items: center;
    padding: 15px 0;
    border-bottom: 1px solid var(--color-line);
  }
  .st.h {
    color: var(--color-mute);
    font-size: 14px;
    padding-block: 0 10px;
  }
  .st > :last-child {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  b {
    font-weight: 500;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .st.k,
  .st.k b {
    font-weight: 600;
  }
  small {
    display: block;
    color: var(--color-mute);
    font-weight: 400;
  }
  .hits,
  .mrr {
    display: flex;
    align-items: center;
    gap: 16px;
  }
  .hits > span {
    flex: 1;
    display: grid;
    grid-template-columns: repeat(25, 1fr);
    gap: 3px;
  }
  .hits i {
    aspect-ratio: 1;
    border-radius: 50%;
    background: var(--color-on-light);
  }
  .hits i.o {
    background: none;
    border: 1.5px solid var(--color-dim-on-light);
  }
  .mrr > span {
    flex: 1;
    position: relative;
    height: 20px;
    margin-right: 6px;
    background: linear-gradient(#b3bac4, #b3bac4) 0 50%/100% 2px no-repeat;
  }
  .mrr i {
    position: absolute;
    top: 3px;
    width: 14px;
    height: 14px;
    margin-left: -7px;
    border-radius: 50%;
    background: var(--color-on-light);
  }
  .axis {
    border: 0;
    padding: 4px 0 0;
  }
  .axis .mrr > span {
    background: none;
    margin-right: 67px;
  }
  em {
    position: absolute;
    transform: translateX(-50%);
    font: 14px var(--font-sans);
    color: var(--color-mute);
  }
  @media (max-width: 700px) {
    .st {
      grid-template-columns: minmax(0, 1fr);
      gap: 10px;
    }
    .axis {
      display: none;
    }
    /* Out of sight, but still each column's name to a screen reader. */
    .st.h {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }
    .st > :last-child {
      text-align: left;
    }
    [data-l]::before {
      content: attr(data-l) " ";
      color: var(--color-mute);
      font-weight: 400;
      font-size: 14px;
    }
  }
  @media (forced-colors: active) {
    .steps .mrr > span {
      forced-color-adjust: none; /* or the line goes */
    }
    .hits i:not(.o),
    .mrr i {
      background: CanvasText;
    }
  }
</style>
