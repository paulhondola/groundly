<script lang="ts">
  import PinnedScene from "#lib/components/PinnedScene.svelte";
  import ScrollStory from "#lib/components/ScrollStory.svelte";
  import SitePage from "#lib/components/SitePage.svelte";
  import Start from "#lib/components/Start.svelte";
  import Step from "#lib/components/Step.svelte";
  import { rewind } from "#lib/research/rewind.ts";
  import Citations from "#lib/research/sections/Citations.svelte";
  import Compare from "#lib/research/sections/Compare.svelte";
  import InShort from "#lib/research/sections/InShort.svelte";
  import Ocr from "#lib/research/sections/Ocr.svelte";
  import Ranking from "#lib/research/sections/Ranking.svelte";
  import Recall from "#lib/research/sections/Recall.svelte";
  import Results from "#lib/research/sections/Results.svelte";
  import Swap from "#lib/research/sections/Swap.svelte";
  import { memory } from "#lib/swarm/objects/memory.ts";
  import { pipeline } from "#lib/swarm/objects/pipeline.ts";
  import { rows } from "#lib/swarm/objects/rows.ts";
  import { scan } from "#lib/swarm/objects/scan.ts";

  const SEARCHING = [pipeline, scan, rows];
  const REMEMBERING = [rows, memory];

  let paused = $state(false); // both stories pause together
</script>

<SitePage
  current="research"
  title="Groundly research"
  description="Groundly’s search as a modular pipeline: swap a stage, score an OCR reading, rank the pages and see what was measured."
>
  <ScrollStory id="story" objects={SEARCHING} bind:paused>
    <Step>
      <h1 class="dune">Swap a stage<br />Keep the rest</h1>
      <p class="lead">
        Groundly’s search is a pipeline of replaceable parts. The thesis asks how much of Groundly
        has to change to compare two OCR engines, or two ways of combining rankings.
      </p>
      <div class="row">
        <a class="btn solid" href="#pipeline">Watch a swap</a><a class="btn" href="#results"
          >See the results</a
        >
      </div>
    </Step>
    <Step>
      <h2>Reading comes first.</h2>
      <p class="lead">
        A scanned page is only a picture. An OCR engine turns it into text, and every later stage
        depends on what it gets right, Romanian diacritics included.
      </p>
    </Step>
    <Step>
      <h2>Then the right page has to win.</h2>
      <p class="lead">
        Groundly searches three ways at once: Keywords (BM25), Meaning (dense) and Weighted terms
        (sparse). It combines the three lists, then a reranker rereads the best candidates.
      </p>
      <span class="says">“Who gets the next chunk of work?”</span>
    </Step>
  </ScrollStory>

  <InShort />

  <PinnedScene
    id="pipeline"
    title="Swap a part. Only what follows runs again."
    label="A lecture page moves through five stages: picture, text, passages, index and results. When the splitter is swapped, it goes back only to the text, and the later stages run again."
    scene={rewind}
    tall={560}
    narrow={480}
    basis={520}
  />
  <Swap />

  <Ocr />
  <Ranking />
  <Results />
  <Compare />
  <Citations />

  <ScrollStory objects={REMEMBERING} bind:paused>
    <Step>
      <h2>Next, a memory of the whole course.</h2>
      <p class="lead">
        Search is good at finding the page that answers a question. Some ideas are spread across a
        semester, with no single page to find.
        <a href="https://arxiv.org/abs/2605.15156">MeMo</a>, published in 2026, stores what the
        documents say in a separate memory model and leaves the main model unchanged.
      </p>
    </Step>
  </ScrollStory>
  <Recall />

  <Start
    title={["Try it on", "your course"]}
    lead="The same pipeline runs on your computer, over your own files."
    flush
  />
</SitePage>
