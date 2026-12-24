<!-- How one passage is scored, combined and reranked. -->
<script lang="ts">
  import Funnel from "#lib/research/Funnel.svelte";
  import RankingDemo from "#lib/research/RankingDemo.svelte";
</script>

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

<style src="./Ranking.css"></style>
