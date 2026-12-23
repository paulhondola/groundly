<!-- Each version of search: queries found in the top 8, MRR and time. -->
<script lang="ts">
  import { QUERIES, VERSIONS } from "./results.ts";

  const [LOW, HIGH] = [0.6, 0.9]; // the ends of the MRR scale
</script>

<div class="steps" id="steps">
  <div class="st h">
    <span>Version</span><span>Exact page in the top 8</span><span>MRR</span><span>Median search</span>
  </div>
  {#each VERSIONS as { name, hits, mrr, ms, note } (name)}
    <div class={["st", note && "k"]}>
      <span
        >{name}{#if note}<small>{note}</small>{/if}</span
      ><span class="hits" data-l="Top 8"
        ><span aria-hidden="true"
          >{#each { length: QUERIES }, i (i)}<i class={[i >= hits && "o"]}></i>{/each}</span
        ><b>{hits} of {QUERIES}</b></span
      ><span class="mrr" data-l="MRR"
        ><span aria-hidden="true"><i style="left: {((mrr - LOW) / (HIGH - LOW)) * 100}%"></i></span
        ><b>{mrr.toFixed(3)}</b></span
      ><span data-l="Median search">{ms} ms</span>
    </div>
  {/each}
  <div class="st axis" aria-hidden="true">
    <span></span><span></span><span class="mrr"
      ><span
        ><em style="left: 0">{LOW}</em><em style="left: 50%">{(LOW + HIGH) / 2}</em><em
          style="left: 100%">{HIGH}</em
        ></span
      ></span
    ><span></span>
  </div>
</div>

<style>
  .steps {
    margin-top: clamp(28px, 3.4vw, 44px);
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
    background: #14171c;
  }
  .hits i.o {
    background: none;
    border: 1.5px solid #7a8492;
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
    background: #14171c;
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
    .st.h,
    .axis {
      display: none;
    }
    .st > :last-child {
      text-align: left;
    }
    .st > [data-l="Median search"]::before,
    .st > .mrr::before {
      content: attr(data-l) " ";
      color: var(--color-mute);
      font-weight: 400;
      font-size: 14px;
    }
  }
</style>
