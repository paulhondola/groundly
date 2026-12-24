<!-- Every measured version of the search, and what hits and MRR mean. -->
<script lang="ts">
  import {
    COURSE_NOTE,
    FILES,
    QUERIES,
    QUERIES_NOTE,
    SOURCES,
    TERMS_NOTE,
    VERSIONS_NOTE,
  } from "#lib/research/results.ts";
  import Versions from "#lib/research/Versions.svelte";
</script>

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

<style src="./Results.css"></style>
