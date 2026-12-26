<script lang="ts">
  import ScrollStory from "#lib/components/ScrollStory.svelte";
  import SitePage from "#lib/components/SitePage.svelte";
  import Start from "#lib/components/Start.svelte";
  import Step from "#lib/components/Step.svelte";
  import Practice from "#lib/study/Practice.svelte";
  import { agentPlay } from "#lib/swarm/objects/agent-play.ts";
  import { book } from "#lib/swarm/objects/book.ts";
  import { connectPlug } from "#lib/swarm/objects/connect-plug.ts";
  import { map } from "#lib/swarm/objects/map.ts";
  import { orb } from "#lib/swarm/objects/orb.ts";
  import { phoneLink } from "#lib/swarm/objects/phone-link.ts";
  import { question } from "#lib/swarm/objects/question.ts";
  import { shareCopies } from "#lib/swarm/objects/share-copies.ts";

  const COURSE = [orb, book, connectPlug, agentPlay, map, question];
  // The question mark, the last shape of the story above, becomes the phone on the way in.
  const AWAY = [question, phoneLink, shareCopies];

  let paused = $state(false); // both stories and the practice badge pause together
</script>

<SitePage
  current="study"
  title="Groundly"
  description="Turn a folder of lectures into a topic map and practice questions, each one traceable to the exact slide. Groundly runs on your computer."
  social="A topic map and practice questions from your own course, each one traceable to the exact slide."
>
  <ScrollStory id="story" objects={COURSE} bind:paused>
    <Step>
      <h1 class="dune">Pick up where<br />you left off</h1>
      <p class="lead">
        Turn a folder of lectures into a topic map and practice questions, each one traceable to the
        exact slide. Groundly runs on your computer and works with the AI agent you already use.
      </p>
      <div class="row">
        <a class="btn solid" href="#practice">Try a question</a><a class="btn" href="#start"
          >Install Groundly</a
        >
      </div>
    </Step>
    <Step id="index">
      <h2>Start with the folder you already have.</h2>
      <p class="lead">
        Groundly reads your slides, notes and scans where they are, in Romanian, English or both. It
        never edits them, and every passage keeps its file and page.
      </p>
      <code class="says cmd">groundly index algorithms ~/Courses/algorithms</code>
    </Step>
    <Step>
      <h2>Plug in your own agent.</h2>
      <p class="lead">
        Groundly writes nothing itself, so you need an AI agent such as Claude Code or Codex. It
        connects with one command over MCP, an open standard that lets agents use other programs.
        Passages from your course go out to it, and the questions it writes come back.
      </p>
      <code class="says cmd">claude mcp add --scope user groundly -- groundly mcp</code>
    </Step>
    <Step>
      <h2>Start it with one button.</h2>
      <p class="lead">
        Ask for a topic map, new questions or grading without leaving Groundly. Your own agent does
        that one job, sealed off from the rest of your files. It works with Claude Code on
        macOS and Linux. <i class="planned">Planned</i> Codex
      </p>
      <span class="says">▸ Create topic map</span>
    </Step>
    <Step>
      <h2>See what the course covers.</h2>
      <p class="lead">
        Your agent groups the lectures into topics, and Groundly looks each one up in your files. If
        even one has no passage behind it, the whole map is sent back.
      </p>
      <code class="says">“Map the topics in algorithms”</code>
    </Step>
    <Step>
      <h2>Practise, then check the page.</h2>
      <p class="lead">
        Every saved question cites a passage in your own course. Miss one and it comes back in a
        later test.
      </p>
      <code class="says">“Write questions on the schedule clause”</code>
    </Step>
  </ScrollStory>

  <section class="band" id="practice">
    <div class="in">
      <h2>You missed this one yesterday.</h2>
      <p class="lead">
        Who gets the next piece of work in a parallel loop? Answer first, then check the slide.
      </p>
      <Practice {paused} />
      <p class="small mt-[28px] text-mute">
        The course, slide and past answers are invented for this demo.
      </p>
      <p class="mt-[22px]"><a href="#start">Set it up for your own course</a></p>
    </div>
  </section>

  <ScrollStory objects={AWAY} bind:paused>
    <Step>
      <h2><i class="planned mb-[16px]">Planned</i> <br />Practise away from your desk.</h2>
      <p class="lead">
        Open Groundly on your phone while it runs on your computer. You pair the phone once over
        Tailscale, your own private network, and every answer is saved back on the computer.
      </p>
    </Step>
    <Step>
      <h2>Index once, share with the course.</h2>
      <p class="lead">
        One file carries the lectures, the topic map and the questions, so classmates can study
        without indexing anything themselves. Your answers and mastery never go in it.
      </p>
      <code class="says cmd">groundly export algorithms</code>
    </Step>
  </ScrollStory>

  <section class="band light">
    <div class="in">
      <h2>Groundly finds and checks. Your agent writes.</h2>
      <div
        class="my-[clamp(28px,4vw,52px)] mb-[clamp(32px,4vw,56px)] grid grid-cols-2 gap-[clamp(28px,5vw,80px)] to-900:grid-cols-[minmax(0,1fr)]"
      >
        <div>
          <h3>On your computer</h3>
          <p class="mt-[10px] text-mute">
            Local models read, index and rank your course. Groundly refuses a question when its
            citation doesn’t resolve, or when searching with the question’s own text fails to find a
            cited passage.
          </p>
        </div>
        <div>
          <h3>In the agent you already use</h3>
          <p class="mt-[10px] text-mute">
            Your agent maps the topics, drafts the questions and grades written answers, on your
            existing plan. It writes the answer keys too, and Groundly can’t prove a key is right.
            That’s why the passage is always there to check.
          </p>
        </div>
      </div>
      <table class="stack">
        <thead>
          <tr>
            <th>Your data</th>
            <th>Where it is kept</th>
            <th>Can it leave your computer?</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Lectures and notes</td>
            <td data-l="Kept">Your own folder, untouched</td>
            <td data-l="Leaves?"><span>The passages your agent looks up, if it uses a cloud model, and any course file you share. <i class="planned">Planned</i> Any backup you make</span></td>
          </tr>
          <tr>
            <td>Index, topic map, questions</td>
            <td data-l="Kept">Groundly’s folder on your disk</td>
            <td data-l="Leaves?"><span>What your agent asks to read, and any course file you share. <i class="planned">Planned</i> Any backup you make</span></td>
          </tr>
          <tr>
            <td>Answers and mastery</td>
            <td data-l="Kept">A separate private file per course</td>
            <td data-l="Leaves?"><span>What your agent reads when you ask it for questions, a test, grading or a report. <i class="planned">Planned</i> Any backup you make</span></td>
          </tr>
          <tr>
            <td>API key</td>
            <td data-l="Kept">There isn’t one</td>
            <td data-l="Leaves?">Groundly never asks for a key or an account</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <Start title={["Start with", "one course"]} lead="Pick the folder you’re studying from this week." />
</SitePage>
