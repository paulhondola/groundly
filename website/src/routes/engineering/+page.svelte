<script lang="ts">
  import PinnedScene from "#lib/components/PinnedScene.svelte";
  import ScrollStory from "#lib/components/ScrollStory.svelte";
  import SitePage from "#lib/components/SitePage.svelte";
  import Start from "#lib/components/Start.svelte";
  import Step from "#lib/components/Step.svelte";
  import { board } from "#lib/engineering/board.ts";
  import { run } from "#lib/engineering/run.ts";
  import { boxes } from "#lib/swarm/objects/boxes.ts";
  import { orb } from "#lib/swarm/objects/orb.ts";

  const OBJECTS = [orb, boxes];

  // The excerpt is shown as it is written: the formatter would rewrap it in the markup.
  const CONTRACT = `[[tool.importlinter.contracts]]
name = "Core module layers"
type = "layers"
layers = [
    "(adapters)",
    "(application)",
    "(ports)",
    "(domain)",
]`;

  let paused = $state(false);
</script>

<SitePage
  current="engineering"
  title="Groundly engineering"
  description="How Groundly is built: one core that routes every request, services it wakes when needed, and a plan for agents that run sealed in a sandbox."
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
    tall={760}
    narrow={660}
    basis={560}
  />
  <div class="band pt-0">
    <p class="in text-mute" id="board-planned">
      <i class="planned">Planned</i> The phone, the runs and sharing modules, the agent bridge, the sandbox and the memory service.
    </p>
  </div>
  <PinnedScene
    id="run"
    title="An agent that never holds the key."
    label="A run key goes from the core to the bridge, never to the agent, which works in a sandbox with one door to Groundly"
    planned
    scene={run}
    tall={900}
    narrow={780}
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

  <section class="band pt-0" id="modules">
    <div class="in">
      <h2>Nine modules, all the same shape.</h2>
      <p class="lead">
        Core is one program divided into modules. The ones marked Planned aren’t built yet. A module can only use another through its
        public package, and what it needs from outside, it asks for through a port.
      </p>
      <ul class="mods">
        <li><b>subjects</b><span>Courses and their folders</span></li>
        <li><b>indexing</b><span>What needs reading again</span></li>
        <li><b>retrieval</b><span>Search and page lookups</span></li>
        <li><b>jobs</b><span>The queue and its history</span></li>
        <li><b>grounding</b><span>Evidence, topic maps and questions</span></li>
        <li><b>runs</b><span>Agent runs and their keys <i class="planned">Planned</i></span></li>
        <li><b>practice</b><span>Tests, answers and mastery</span></li>
        <li><b>sharing</b><span>Export and import <i class="planned">Planned</i></span></li>
        <li><b>system</b><span>Status, models and idle services</span></li>
      </ul>
      <div class="inside">
        <div>
          <h3>Inside every module</h3>
          <ol class="layers">
            <li><b>Adapters</b><span>Databases and services</span></li>
            <li><b>Application</b><span>What can be asked for</span></li>
            <li><b>Ports</b><span>What it needs from outside</span></li>
            <li><b>Domain</b><span>The rules, in plain Python</span></li>
          </ol>
          <p class="text-mute">
            Each layer may use only the ones below it. The rules at the bottom know nothing
            about FastAPI, SQLite or any model.
          </p>
        </div>
        <div>
          <h3>And the build enforces it</h3>
          <!-- svelte-ignore a11y_no_noninteractive_tabindex (a long line scrolls from the keyboard) -->
          <pre tabindex="0"><code>{CONTRACT}</code></pre>
          <p class="text-mute">
            One import in the wrong direction fails the build. Shortened from
            <a
              href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/pyproject.toml"
              >pyproject.toml</a
            >, where the rule also lists the modules built by then.
          </p>
        </div>
      </div>
    </div>
  </section>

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
            <td data-l="Does">Tools for the agent. Starting one from the page is planned</td>
          </tr>
          <tr>
            <td>Sandbox <i class="planned">Planned</i></td>
            <td data-l="Built with">Seatbelt on macOS, bubblewrap on Linux</td>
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
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/v2/architecture-map.md"
          >Architecture map</a
        >
        &nbsp;
        <a
          href="https://github.com/paulhondola/groundly/blob/3d0557e9502ef197970af347ccc2c2fd591a583d/docs/superpowers/specs/2026-12-09-v2-architecture-design.md"
          >Decisions and reasons</a
        >
      </p>
    </div>
  </section>

  <section class="band" id="paul">
    <div class="in about">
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

<style>
  .mods {
    list-style: none;
    margin: clamp(28px, 3.4vw, 44px) 0 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    border-top: 1px solid var(--color-line);
  }
  .mods li {
    padding: 16px 18px 16px 0;
    border-bottom: 1px solid var(--color-line);
    display: grid;
    gap: 2px;
  }
  .mods b {
    font: 500 16px/1.5 var(--font-mono);
  }
  .mods span {
    color: var(--color-mute);
    font-size: 16px;
  }
  .inside {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: clamp(32px, 5vw, 80px);
    margin-top: clamp(40px, 5vw, 68px);
  }
  .inside p {
    margin-top: 16px;
    font-size: 16px;
  }
  .layers {
    list-style: none;
    margin: 18px 0 0;
    padding: 0;
    display: grid;
    gap: 6px;
  }
  .layers li {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    align-items: center;
    border: 1px solid var(--color-line);
    border-radius: 10px;
    background: var(--color-panel);
    padding: 13px 18px;
  }
  .layers b {
    font-weight: 560;
  }
  .layers span {
    color: var(--color-mute);
    font-size: 15px;
    text-align: right;
  }
  .layers li:last-child {
    background: var(--color-ink);
    color: #101318;
    border-color: var(--color-ink);
  }
  .layers li:last-child span {
    color: #3c4450;
  }
  pre {
    margin: 18px 0 0;
    background: var(--color-panel);
    border: 1px solid var(--color-line);
    border-radius: 12px;
    padding: 20px 22px;
    overflow-x: auto;
    font-size: 15px;
    line-height: 1.62;
  }
  .about {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.25fr);
    gap: clamp(28px, 5vw, 80px);
    align-items: start;
  }
  @media (max-width: 900px) {
    .inside,
    .about {
      grid-template-columns: minmax(0, 1fr);
    }
    .mods {
      grid-template-columns: 1fr 1fr;
    }
  }
  @media (max-width: 480px) {
    .mods {
      grid-template-columns: minmax(0, 1fr);
    }
    .mods li {
      padding-block: 12px;
    }
    .layers li {
      padding-inline: 14px;
    }
  }
</style>
