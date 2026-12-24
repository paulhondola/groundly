<!-- How many wrong citations the gates let through. -->
<script lang="ts">
  import Gate from "#lib/research/Gate.svelte";
  import { GATES, MAPS_NOTE } from "#lib/research/results.ts";

  const { questions, topics } = GATES;
  const percent = ({ passed, total }: { passed: number; total: number }) =>
    Math.round((passed / total) * 100);
</script>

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

<style src="./Citations.css"></style>
