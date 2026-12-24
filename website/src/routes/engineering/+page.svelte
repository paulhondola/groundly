<script lang="ts">
  import PinnedScene from "#lib/components/PinnedScene.svelte";
  import ScrollStory from "#lib/components/ScrollStory.svelte";
  import SitePage from "#lib/components/SitePage.svelte";
  import Start from "#lib/components/Start.svelte";
  import Step from "#lib/components/Step.svelte";
  import Modules from "#lib/engineering/Modules.svelte";
  import { board } from "#lib/engineering/board.ts";
  import { run } from "#lib/engineering/run.ts";
  import { boxes } from "#lib/swarm/objects/boxes.ts";
  import { orb } from "#lib/swarm/objects/orb.ts";

  const OBJECTS = [orb, boxes];

  let paused = $state(false);
</script>

<SitePage
  current="engineering"
  title="Groundly engineering"
  description="How Groundly is built: one core that routes every request, services it wakes when needed, and agents that run sealed in a sandbox."
>
  <ScrollStory id="story" objects={OBJECTS} bind:paused>
    <Step>
      <h1 class="dune">Every request<br />One path</h1>
      <p class="lead">
        Groundly is a small core that routes every request, and a set of services it wakes only when
        they’re needed. The core, the services and their models run on one computer. Designed and
        built by Paul Hondola.
      </p>
      <div class="row">
        <a class="btn solid" href="#board">Follow a request</a><a class="btn" href="#run"
          >Follow an agent run</a
        >
      </div>
    </Step>
  </ScrollStory>

  <PinnedScene
    id="board"
    title="Four ways in, one core."
    label="Page, terminal, agent and phone send requests into the core, which routes them to search, the agent bridge, the sandbox and a memory service"
    scene={board}
    tall={560}
    narrow={480}
    basis={560}
  />
  <div class="band pt-0">
    <p class="in text-mute" id="board-planned">
      <i class="planned">Planned</i> The phone and the memory service.
    </p>
  </div>
  <PinnedScene
    id="run"
    title="An agent that never holds the run key."
    label="A run key goes from the core to the bridge, never to the agent, which works in a sandbox with one door to Groundly"
    scene={run}
    tall={660}
    narrow={560}
    basis={560}
  />

  <section class="band" id="flexible">
    <div class="in">
      <h2>What it takes to replace a part.</h2>
      <p class="lead">
        Each boundary is there so that one thing can change without the rest noticing.
      </p>
      <table class="stack mt-[32px]">
        <thead>
          <tr>
            <th>Replace</th>
            <th>What changes</th>
            <th>What stays</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>The OCR engine</td>
            <td data-l="Changes">
              One adapter in the search service, and the line that registers it
            </td>
            <td data-l="Stays">Core, the page and every citation rule</td>
          </tr>
          <tr>
            <td>The agent <i class="planned">Planned</i></td>
            <td data-l="Changes">One profile in the bridge</td>
            <td data-l="Stays">Core, the sandbox rules and the run key</td>
          </tr>
          <tr>
            <td>The page</td>
            <td data-l="Changes">The page itself. Its types come from the API</td>
            <td data-l="Stays">Core and every other way in</td>
          </tr>
          <tr>
            <td>Nothing, but add a service</td>
            <td data-l="Changes">The service, a port for it and an adapter</td>
            <td data-l="Stays">The callers, the path and the other services</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <Modules />

  <section class="band light" id="stack">
    <div class="in">
      <h2>What it’s built with.</h2>
      <table class="stack mt-[32px]">
        <thead>
          <tr>
            <th>Part</th>
            <th>Technologies</th>
            <th>What they do here</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Page</td>
            <td data-l="Built with">
              SvelteKit, Svelte 5, TypeScript, Tailwind CSS, TanStack Query
            </td>
            <td data-l="Does">A static page with types generated from the API</td>
          </tr>
          <tr>
            <td>Terminal</td>
            <td data-l="Built with">Typer</td>
            <td data-l="Does">A thin client of the same server</td>
          </tr>
          <tr>
            <td>Core</td>
            <td data-l="Built with">Python, FastAPI, Mediary, Dishka, SQLAlchemy</td>
            <td data-l="Does">The API, the one path for every message, and the wiring</td>
          </tr>
          <tr>
            <td>Agents</td>
            <td data-l="Built with">FastMCP, Agent Client Protocol</td>
            <td data-l="Does">Gives an agent its tools, and starts it from the page</td>
          </tr>
          <tr>
            <td>Sandbox</td>
            <td data-l="Built with"><span>Seatbelt on macOS. <i class="planned">Planned</i> bubblewrap on Linux</span></td>
            <td data-l="Does">Keeps an agent out of the student’s files</td>
          </tr>
          <tr>
            <td>Search and models</td>
            <td data-l="Built with">BGE-M3, BGE reranker, MLX, PyTorch</td>
            <td data-l="Does">
              Meaning, weighted terms and reranking on the student’s machine
            </td>
          </tr>
          <tr>
            <td>Reading files</td>
            <td data-l="Built with">Docling, RapidOCR, ONNX Runtime</td>
            <td data-l="Does">Text and page numbers from slides, documents and scans</td>
          </tr>
          <tr>
            <td>Storage</td>
            <td data-l="Built with">SQLite, sqlite-vec, FTS5</td>
            <td data-l="Does">
              Course data, vectors and keyword search without a database server
            </td>
          </tr>
          <tr>
            <td>Tracing</td>
            <td data-l="Built with">OpenTelemetry</td>
            <td data-l="Does">One trace per request, across every process</td>
          </tr>
          <tr>
            <td>Quality</td>
            <td data-l="Built with">
              pytest, Playwright, import-linter, Pyrefly, Ruff, GitHub Actions
            </td>
            <td data-l="Does">Tests, architecture rules and types, checked on every build</td>
          </tr>
        </tbody>
      </table>
      <p class="src">
        <a
          href="https://github.com/paulhondola/groundly/blob/d89539b5ad5e61ee558d8f5f6a79fa4b021417c1/docs/v2/architecture-map.md"
          >Architecture map</a
        >
        &nbsp;
        <a
          href="https://github.com/paulhondola/groundly/blob/d89539b5ad5e61ee558d8f5f6a79fa4b021417c1/docs/superpowers/specs/2026-12-09-v2-architecture-design.md"
          >Decisions and reasons</a
        >
      </p>
    </div>
  </section>

  <section class="band" id="paul">
    <div class="in beside">
      <h2>Designed and built by Paul Hondola.</h2>
      <div>
        <p class="lead mt-0">
          Groundly is his bachelor thesis in Computers and Information Technology at
          Universitatea Politehnica Timișoara. He designed the core, the services around it and
          the study page.
        </p>
        <div class="row mt-[26px]">
          <a class="btn solid" href="https://www.linkedin.com/in/paulhondola/">LinkedIn</a
          ><a class="btn" href="https://github.com/paulhondola">GitHub</a>
        </div>
      </div>
    </div>
  </section>

  <Start
    title={["Run it", "yourself"]}
    lead="The core, the services and their models run on your own computer."
    flush
  />
</SitePage>
