<!-- What the page has found so far, and what is still open. -->
<script lang="ts">
  import {
    COURSE_NOTE,
    FILES,
    QUERIES,
    REBUILD,
    SPLITTER,
    VERSIONS,
  } from "#lib/research/results.ts";

  // The first version, the last one without the reranker, then splitting before and after.
  const meaning = VERSIONS[0];
  const [unranked, before, after] = VERSIONS.slice(-3);
</script>

<section class="band" id="short">
  <div class="in">
    <h2>In short.</h2>
    <div class="bar">
      <h3>The question</h3>
      <p>
        How much of Groundly has to change to compare two OCR engines, or two ways of combining
        rankings? The claim is that its core and the shared pipeline stay as they are.
      </p>
    </div>
    <div class="bar">
      <h3>So far</h3>
      <ul>
        <li>
          <a href="#results">The reranker</a> moved the right page higher: MRR, which rises as it or a neighbour
          nears first place, went from {unranked.mrr.toFixed(3)} to {before.mrr.toFixed(3)}.
        </li>
        <li>
          Splitting by structure <a href="#compare">was a tie</a>: MRR {before.mrr.toFixed(3)} before,
          {after.mrr.toFixed(3)} after, on {QUERIES} queries.
        </li>
        <li>
          Meaning alone found the exact page about as often as the full search: {meaning.hits} and
          {after.hits} times.
        </li>
        <li>
          <a href="#pipeline">Swapping the splitter</a> keeps the text already read: indexing {FILES}
          files again took {REBUILD.seconds} seconds, not {SPLITTER.seconds[1]}.
        </li>
      </ul>
      <p class="text-mute">{COURSE_NOTE}</p>
    </div>
    <div class="bar">
      <h3>Still open</h3>
      <p>
        The question itself. <a href="#ocr">Two more OCR engines</a> and
        <a href="#ranking">a second way to combine rankings</a> are planned, so what they change
        hasn’t been counted.
      </p>
    </div>
  </div>
</section>
