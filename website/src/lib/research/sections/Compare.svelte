<!-- The comparison card, filled in for the splitter, and how the next ones will be tested. -->
<script lang="ts">
  import Interval from "#lib/research/Interval.svelte";
  import Moves from "#lib/research/Moves.svelte";
  import {
    BUILD_NOTE,
    EXACT_ONLY_NOTE,
    improved,
    INTERVAL_NOTE,
    QUERIES,
    SPLITTER,
    VERSIONS,
  } from "#lib/research/results.ts";

  // The last two versions: splitting before and after.
  const [before, after] = VERSIONS.slice(-2);
  const moved = SPLITTER.moves.length;
  const better = SPLITTER.moves.filter(improved).length;
</script>

<section class="band" id="compare">
  <div class="in">
    <h2>Every comparison gets the same card.</h2>
    <p class="lead">
      An average can hide what happened, so each change is shown query by query, with its
      uncertainty and its cost. This is the first one: splitting text by structure, against the
      splitter Groundly used before.
    </p>
    <div class="card">
      <h3 class="verdict">A tie on ranking.</h3>
      <div class="cols">
        <div>
          <h4>Where {moved} queries moved</h4>
          <p class="places text-mute">Place of the right page before (circle) and after (arrow).</p>
          <Moves />
        </div>
        <div>
          <div class="tally">
            <div><b>{better}</b>better</div>
            <div><b>{QUERIES - moved}</b>the same</div>
            <div><b>{moved - better}</b>worse</div>
          </div>
          <table>
            <thead>
              <tr>
                <td></td>
                <th class="n">Before</th>
                <th class="n">After</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Exact page in top 8, of {QUERIES}</td>
                <td class="n">{before.hits}</td>
                <td class="n">{after.hits}</td>
              </tr>
              <tr>
                <td>Within one page, of {QUERIES}</td>
                <td class="n">{SPLITTER.near[0]}</td>
                <td class="n">{SPLITTER.near[1]}</td>
              </tr>
              <tr>
                <td>MRR</td>
                <td class="n">{before.mrr.toFixed(3)}</td>
                <td class="n">{after.mrr.toFixed(3)}</td>
              </tr>
              <tr>
                <td>Index from nothing</td>
                <td class="n">{SPLITTER.seconds[0]} s</td>
                <td class="n">{SPLITTER.seconds[1]} s</td>
              </tr>
            </tbody>
          </table>
          <p class="text-mute">{BUILD_NOTE}</p>
          <h4 class="next">Difference in MRR</h4>
          <Interval />
          <p class="text-mute">
            {INTERVAL_NOTE} The new splitter was accepted because it stayed within limits set beforehand.
          </p>
        </div>
      </div>
    </div>
    <p class="src">
      {EXACT_ONLY_NOTE} The interval was worked out for this page by
      resampling the recorded changes.
      <a href={SPLITTER.source.href}>{SPLITTER.source.label}</a>
    </p>

    <h3 class="sub">How the next ones will be tested</h3>
    <table class="stack">
      <thead>
        <tr>
          <th>Comparison</th>
          <th>Held fixed</th>
          <th>Measured</th>
          <th>Shown as</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Three OCR engines</td>
          <td data-l="Held fixed">Pages, splitter, index and search</td>
          <td data-l="Measured">
            Word F1, precision and recall for each page type and language, then hits and MRR. Time,
            memory and energy per page.
          </td>
          <td data-l="Shown as">
            One dot per page for each engine, accuracy against speed, then this card
          </td>
        </tr>
        <tr>
          <td>Two ways to combine</td>
          <td data-l="Held fixed">Index, queries and reranker</td>
          <td data-l="Measured">Hits and MRR on the same rankings</td>
          <td data-l="Shown as">This card</td>
        </tr>
        <tr>
          <td>Splitting where the topic changes</td>
          <td data-l="Held fixed">Extracted text, models and queries</td>
          <td data-l="Measured">
            Hits and MRR, passage lengths, and the extra time to find the topic changes
          </td>
          <td data-l="Shown as">This card</td>
        </tr>
      </tbody>
    </table>
  </div>
</section>

<style src="./Compare.css"></style>
