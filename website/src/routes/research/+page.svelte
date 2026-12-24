<script lang="ts">
  import PinnedScene from "#lib/components/PinnedScene.svelte";
  import ScrollStory from "#lib/components/ScrollStory.svelte";
  import SitePage from "#lib/components/SitePage.svelte";
  import Start from "#lib/components/Start.svelte";
  import Step from "#lib/components/Step.svelte";
  import Census from "#lib/research/Census.svelte";
  import Funnel from "#lib/research/Funnel.svelte";
  import Gate from "#lib/research/Gate.svelte";
  import Interval from "#lib/research/Interval.svelte";
  import Moves from "#lib/research/Moves.svelte";
  import OcrDemo from "#lib/research/OcrDemo.svelte";
  import RankingDemo from "#lib/research/RankingDemo.svelte";
  import {
    BUILD_NOTE,
    COURSE_NOTE,
    EXACT_ONLY_NOTE,
    FILES,
    GATES,
    improved,
    INTERVAL_NOTE,
    MAPS_NOTE,
    QUERIES,
    QUERIES_NOTE,
    REBUILD,
    SOURCES,
    SPLITTER,
    TERMS_NOTE,
    TIMES_NOTE,
    TRIAL,
    TRIAL_NOTE,
    VERSIONS,
    VERSIONS_NOTE,
  } from "#lib/research/results.ts";
  import { rewind } from "#lib/research/rewind.ts";
  import Versions from "#lib/research/Versions.svelte";
  import { memory } from "#lib/swarm/objects/memory.ts";
  import { pipeline } from "#lib/swarm/objects/pipeline.ts";
  import { rows } from "#lib/swarm/objects/rows.ts";
  import { scan } from "#lib/swarm/objects/scan.ts";

  const SEARCHING = [pipeline, scan, rows];
  const REMEMBERING = [rows, memory];

  // The comparison card: the last two versions, splitting before and after.
  const [before, after] = VERSIONS.slice(-2);
  // The short answer: the first version, and the last one without the reranker.
  const meaning = VERSIONS[0];
  const unranked = VERSIONS.at(-3)!;
  const moved = SPLITTER.moves.length;
  const better = SPLITTER.moves.filter(improved).length;
  const { questions, topics } = GATES;
  const percent = ({ passed, total }: { passed: number; total: number }) =>
    Math.round((passed / total) * 100);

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

  <PinnedScene
    id="pipeline"
    title="Swap a part. Only what follows runs again."
    label="A lecture page moves through five stages: picture, text, passages, index and results. When the splitter is swapped, it goes back only to the text, and the later stages run again."
    scene={rewind}
    tall={560}
    narrow={480}
    basis={520}
  />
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

  <section class="band pt-0" id="ocr">
    <div class="in">
      <h2>Some lectures are only pictures.</h2>
      <Census />

      <h3 class="sub">How do you score a reading?</h3>
      <p class="text-mute">
        Each engine’s text is compared with a checked copy, word by word. Choose a mistake to see
        which score catches it.
      </p>
      <OcrDemo />
      <p class="small mt-[14px] text-mute">
        The slide and the mistakes are invented, and don’t come from any engine. Words of one or two
        letters aren’t scored. Romanian pages get one more score: how many words with ă, â, î, ș or ț
        come through intact.
      </p>

      <h3 class="sub">The three engines</h3>
      <table class="stack">
        <thead>
          <tr>
            <th>Engine</th>
            <th>How it reads a page</th>
            <th>Size</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Docling with RapidOCR</td>
            <td data-l="Reads by">
              Finds the layout, then recognises the characters in each region. This is what Groundly
              uses today.
            </td>
            <td data-l="Size">Several small models</td>
          </tr>
          <tr>
            <td>
              <a href="https://huggingface.co/ibm-granite/granite-docling-258M">Granite-Docling</a> <i class="planned">Planned</i>
            </td>
            <td data-l="Reads by">
              One compact vision-language model turns the page image straight into structured text.
            </td>
            <td data-l="Size">258 million parameters</td>
          </tr>
          <tr>
            <td><a href="https://arxiv.org/abs/2509.22186">MinerU2.5</a> <i class="planned">Planned</i></td>
            <td data-l="Reads by">
              A vision-language model maps the layout on a small copy, then reads each region at full
              resolution.
            </td>
            <td data-l="Size">1.2 billion parameters</td>
          </tr>
        </tbody>
      </table>
      <div class="bar">
        <h3>What a new engine has to beat</h3>
        <ol>
          <li>
            Its word F1 is at least 0.05 higher than Docling’s in Romanian and in English, with no
            drop in precision.
          </li>
          <li>Search still finds the right page as often.</li>
          <li>Indexing takes at most 1.5 times as long, and no file that worked before fails.</li>
          <li>It also runs on computers without Apple Silicon, through PyTorch and Transformers.</li>
        </ol>
        <p class="text-mute">
          An early trial showed why precision and time are on the list. {TRIAL_NOTE}
        </p>
      </div>
      <p class="src">
        These rules were written down before the full comparison.
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/superpowers/specs/2026-11-25-ocr-reader-interface-design.md"
          >OCR benchmark design</a
        >
        &nbsp;
        <a href={TRIAL.source.href}>{TRIAL.source.label}</a>
      </p>
    </div>
  </section>

  <section class="band pt-0" id="ranking">
    <div class="in">
      <h2>How a page earns its place.</h2>
      <p class="lead">
        A student asks “Who gets the next chunk of work?” Follow the passage on page 35 through every
        sum Groundly does.
      </p>
      <div class="sums">
        <div class="three">
          <div>
            <h3>Keywords (BM25)</h3>
            <p>
              Rare words count more. Repeating a word helps less each time, and long passages are
              marked down.
            </p>
            <div class="fx">
              <span>Σ IDF ×</span><span class="fr"
                ><span>f × (k₁ + 1)</span><span>f + k₁ × (1 − b + b × length / average)</span></span
              >
            </div>
            <p class="ex">next 1.9 + chunk 3.4 + work 1.1 = <b>6.4</b></p>
            <p class="pl">2nd place</p>
            <small>f is how often the word appears. k₁ = 1.2 and b = 0.75, fixed by SQLite.</small>
          </div>
          <div>
            <h3>Meaning (dense)</h3>
            <p>
              BGE-M3 turns the question and the passage into 1,024 numbers each. The closer they
              point, the higher the score.
            </p>
            <div class="fx"><span>cos(question, passage)</span></div>
            <p class="ex">cosine similarity = <b>0.71</b></p>
            <p class="pl">1st place</p>
            <small>Every passage is compared, with no shortcuts.</small>
          </div>
          <div>
            <h3>Weighted terms (sparse)</h3>
            <p>
              BGE-M3 also gives each word a learned weight. Words found in both the question and the
              passage are multiplied and added.
            </p>
            <div class="fx"><span>Σ question weight × passage weight</span></div>
            <p class="ex">next .18×.15 + chunk .31×.29 + work .16×.08 = <b>0.130</b></p>
            <p class="pl">2nd place</p>
            <small>The weights come from the model. Nobody sets them by hand.</small>
          </div>
        </div>
        <div class="join">
          <div>
            <h3>Combine</h3>
            <p>
              The three scores are on different scales, so they’re never added. Only the places
              count, and every list has the same say.
            </p>
          </div>
          <div
            class="eq"
            role="img"
            aria-label="One over 60 plus 2, plus one over 60 plus 1, plus one over 60 plus 2, equals 0.0487"
          >
            <span class="contents" aria-hidden="true">
              <span class="fr"><span>1</span><span>60 + <b>2</b></span></span><i>+</i><span class="fr"
                ><span>1</span><span>60 + <b>1</b></span></span
              ><i>+</i><span class="fr"><span>1</span><span>60 + <b>2</b></span></span><i>=</i><strong
                >0.0487</strong
              >
            </span>
          </div>
        </div>
        <div class="join">
          <div>
            <h3>Rerank</h3>
            <p>
              BGE-reranker-v2-m3 reads the question and each passage together and gives one new score.
              That score alone decides the final order.
            </p>
          </div>
          <Funnel />
        </div>
      </div>
      <p class="small mt-[14px] text-mute">
        The passage, its scores and its places are invented. The formulas, constants and list sizes
        are Groundly’s own.
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/services/rag/src/groundly_rag/channels.py"
          >Search code</a
        >
        &nbsp;
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/services/rag/src/groundly_rag/retrieval.py"
          >Combining and reranking code</a
        >
      </p>
      <h3 class="sub">What if one search were missing?</h3>
      <p class="text-mute">Turn searches on and off and watch where page 35 lands among six pages.</p>
      <RankingDemo />
      <p class="small mt-[14px] text-mute">
        Invented passages, ranks and reranker scores, for illustration.
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/services/rag/src/groundly_rag/retrieval.py"
          >Read the ranking code</a
        >
      </p>
    </div>
  </section>

  <section class="band light" id="results">
    <div class="in">
      <h2>On a real course, the reranker made the difference.</h2>
      <p class="lead">
        Every version answered the same {QUERIES} queries over the same {FILES} files. {VERSIONS_NOTE}
      </p>
      <div class="how">
        <div>
          <h3>Hit: was it found?</h3>
          <div class="slots" aria-hidden="true">
            <i></i><i></i><i class="t">✓</i><i></i><i></i><i></i><i></i><i></i>
          </div>
          <p>The right page is somewhere in the first eight results, so this query counts as a hit.</p>
        </div>
        <div>
          <h3>MRR: how high was it?</h3>
          <div class="slots" aria-hidden="true">
            <i>1</i><i>½</i><i class="t">⅓</i><i>¼</i><i>⅕</i><i>⅙</i><i>⅐</i><i>⅛</i>
          </div>
          <p>
            Third place earns 1/3. MRR is the average over all {QUERIES} queries, so 1.0 would mean
            always first. For MRR, a neighbouring page counts too.
          </p>
        </div>
      </div>
      <Versions />
      <p class="src">
        Each dot is one of the {QUERIES} queries. {TERMS_NOTE}
        {COURSE_NOTE}
        {QUERIES_NOTE}
      </p>
      <p class="src">
        <a href={SOURCES.phase3.href}>{SOURCES.phase3.label}</a>
        &nbsp;
        <a href={SOURCES.phase5a.href}>{SOURCES.phase5a.label}</a>
        &nbsp;
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/v2/baseline.md"
          >Version 1 baseline and commands</a
        >
      </p>
      <!-- The paper goes here. Fill in the title, authors, one line on what it shows and the link, then remove "hidden". -->
      <aside id="paper" hidden>
        <!-- svelte-ignore a11y_missing_content (filled in with the paper; hidden until then) -->
        <h3></h3>
        <p></p>
        <!-- svelte-ignore a11y_invalid_attribute (the paper's address goes here) -->
        <a class="btn" href="#">Read the paper</a>
      </aside>
    </div>
  </section>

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

  <section class="band">
    <div class="in">
      <h2>How often does a wrong citation get through?</h2>
      <p class="lead">
        Groundly searches again before it saves a topic map or a question an agent wrote. To test those checks,
        version 1’s maps and questions were replayed along with deliberate mismatches. Each bright dot
        is a mismatch that slipped past.
      </p>
      <div class="gates">
        <Gate
          title="Questions citing the wrong passage"
          label="{questions.total} wrong citations, {questions.passed} accepted"
          total={questions.total}
          passed={questions.passed}
        >
          <p><b>{questions.passed} of {questions.total} passed</b>, about {percent(questions)}%.</p>
          <p class="text-mute">
            Of {questions.real} real questions, {questions.realPassed} passed.
          </p>
        </Gate>
        <Gate
          title="Topics taken from a different course"
          label="{topics.total} topics from other courses, {topics.passed} accepted"
          total={topics.total}
          passed={topics.passed}
        >
          <p>
            <b>{topics.passed} of {topics.total} passed</b>, about {percent(topics)}%. {MAPS_NOTE}
          </p>
          <p class="text-mute">Of {topics.real} real topics, {topics.realPassed} passed.</p>
        </Gate>
      </div>
      <p class="src">
        These checks show that a question or topic is about the passages behind it. They don’t show
        that an answer key or summary is right.
        <a href={questions.source.href}>{questions.source.label}</a>
      </p>
    </div>
  </section>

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
  <section class="band pt-0">
    <div class="in">
      <h2>Remembered, then checked.</h2>
      <p class="lead">
        This is future work, after the bachelor thesis. Groundly’s design already keeps a place for
        it, beside search and never mixed into it.
      </p>
      <div class="recall">
        <div>
          <small>Search</small>
          <h3>Finds passages</h3>
          <p class="text-mute">
            Returns the course’s own words, with the file and page. This is the only thing Groundly
            shows as a citation.
          </p>
        </div>
        <div>
          <small>Recall, with MeMo</small>
          <h3>Connects ideas</h3>
          <p class="text-mute">
            Returns a new answer drawn from the whole course. It’s generated text, so it never counts
            as a citation.
          </p>
        </div>
        <div>
          <small>Then Groundly checks</small>
          <h3>Looks for evidence</h3>
          <p class="text-mute">
            It searches the course for each recalled answer and marks it “supported”, with the
            passages, or “no supporting evidence found”.
          </p>
        </div>
      </div>
      <p class="src">
        <a href="https://arxiv.org/abs/2605.15156">MeMo: Memory as a Model</a>, Quek et al., 2026
        &nbsp;
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/superpowers/specs/2026-12-09-v2-architecture-design.md"
          >Where it fits in Groundly</a
        >
      </p>
    </div>
  </section>

  <Start
    title={["Try it on", "your course"]}
    lead="The same pipeline runs on your computer, over your own files."
    flush
  />
</SitePage>

<style>
  .fail {
    margin-top: 40px;
    border-left: 2px solid var(--color-ink);
    padding: 4px 0 4px 22px;
  }
  .fail p {
    margin-top: 8px;
  }
  .bar {
    margin-top: clamp(28px, 3.4vw, 44px);
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
    gap: 16px clamp(24px, 5vw, 80px);
  }
  .bar :is(ol, ul) {
    margin: 0;
    padding-left: 22px;
    max-width: 52ch;
    display: grid;
    gap: 8px;
  }
  .bar p {
    grid-column: 2;
  }
  .sums {
    margin-top: clamp(28px, 3.4vw, 44px);
    border: 1px solid var(--color-line);
    border-radius: 18px;
    background: var(--color-panel);
    overflow: hidden;
  }
  .three {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
  }
  .three > div {
    padding: clamp(18px, 2.2vw, 28px);
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .three > div + div {
    border-left: 1px solid var(--color-line);
  }
  .three p {
    font-size: 16px;
  }
  .three small {
    color: var(--color-mute);
  }
  .three .pl {
    font-size: 24px;
    font-weight: 560;
    letter-spacing: -0.03em;
    margin-top: auto;
  }
  .three .ex {
    font-size: 15px;
    font-variant-numeric: tabular-nums;
    color: var(--color-soft);
  }
  .ex b {
    color: var(--color-bright);
  }
  .fx {
    min-height: 78px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 8px;
    font-size: 15px;
    background: var(--color-bg);
    border-radius: 10px;
    padding: 10px 14px;
  }
  .fr {
    display: inline-grid;
    text-align: center;
  }
  .fr > :first-child {
    border-bottom: 1.5px solid currentColor;
    padding: 0 6px 3px;
  }
  .fr > :last-child {
    padding: 3px 6px 0;
  }
  .fx .fr {
    font-size: 14px;
  }
  .join {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.35fr);
    gap: clamp(20px, 4vw, 56px);
    align-items: center;
    border-top: 1px solid var(--color-line);
    padding: clamp(20px, 2.6vw, 34px) clamp(18px, 2.2vw, 28px);
  }
  .join p {
    margin-top: 8px;
    font-size: 16px;
  }
  .eq {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px clamp(8px, 1.4vw, 18px);
    font-size: clamp(17px, 1.7vw, 22px);
    font-variant-numeric: tabular-nums;
  }
  .eq i {
    font-style: normal;
    color: var(--color-mute);
  }
  .eq strong {
    font-size: clamp(28px, 3vw, 42px);
    font-weight: 560;
    letter-spacing: -0.04em;
  }
  .how {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: clamp(28px, 5vw, 80px);
    margin-top: clamp(28px, 3.4vw, 44px);
  }
  .how p {
    margin-top: 12px;
    font-size: 16px;
  }
  .slots {
    display: grid;
    grid-template-columns: repeat(8, 1fr);
    gap: 6px;
    margin-top: 14px;
  }
  .slots i {
    height: 40px;
    border: 1.5px solid #98a1ad;
    border-radius: 8px;
    display: grid;
    place-items: center;
    font: 500 16px var(--font-sans);
    color: var(--color-mute-on-light);
  }
  .slots .t {
    background: var(--color-on-light);
    border-color: var(--color-on-light);
    color: var(--color-bright);
  }
  #paper {
    margin-top: 36px;
    border-top: 1px solid var(--color-line);
    padding-top: 28px;
  }
  #paper p {
    margin: 8px 0 18px;
  }
  .card {
    margin-top: clamp(28px, 3.4vw, 44px);
    border: 1px solid var(--color-line);
    border-radius: 18px;
    background: var(--color-panel);
    padding: clamp(20px, 3vw, 40px);
  }
  .verdict {
    font-size: clamp(24px, 2.6vw, 34px);
  }
  .cols {
    display: grid;
    grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
    gap: clamp(28px, 5vw, 72px);
    margin-top: 28px;
  }
  .cols h4 {
    margin: 0 0 14px;
    font-size: 16px;
    font-weight: 560;
  }
  .cols h4.next {
    margin-top: 26px;
  }
  .cols table {
    margin-top: 20px;
    font-size: 16px;
  }
  .cols td,
  .cols th {
    padding-block: 10px;
    font-size: 15px;
  }
  .cols td:last-child,
  .cols th:last-child {
    padding-right: 0;
  }
  .cols .n {
    white-space: nowrap;
  }
  .cols p {
    font-size: 16px;
    margin-top: 8px;
  }
  .cols p.places {
    margin: -8px 0 14px;
  }
  .tally {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 14px;
    color: var(--color-mute);
  }
  .tally b {
    display: block;
    color: var(--color-ink);
    font-size: clamp(32px, 3.4vw, 46px);
    line-height: 1.05;
    letter-spacing: -0.045em;
    font-weight: 560;
  }
  .gates {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: clamp(32px, 5vw, 80px);
    margin-top: clamp(28px, 3.4vw, 48px);
  }
  .recall {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 14px;
    margin-top: clamp(28px, 3.4vw, 48px);
  }
  .recall > div {
    border: 1px solid var(--color-line);
    border-radius: 14px;
    background: var(--color-panel);
    padding: 22px;
  }
  .recall small {
    color: var(--color-mute);
  }
  .recall h3 {
    margin: 6px 0 10px;
  }
  .recall p {
    font-size: 16px;
  }
  @media (max-width: 900px) {
    .bar,
    .three,
    .join,
    .how,
    .cols,
    .gates,
    .recall {
      grid-template-columns: minmax(0, 1fr);
    }
    .bar p {
      grid-column: 1;
    }
    .three > div + div {
      border-left: 0;
      border-top: 1px solid var(--color-line);
    }
    .fx {
      min-height: 0;
    }
  }
</style>
