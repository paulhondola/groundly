<!-- Core's modules, the layers inside each one, and the rule that keeps them apart. -->
<script lang="ts">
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
</script>

<section class="band pt-0" id="modules">
  <div class="in">
    <h2>Nine modules, all the same shape.</h2>
    <p class="lead">
      Core is one program divided into modules. A module can only use another through its public
      package, and what it needs from outside, it asks for through a port.
    </p>
    <ul class="mods">
      <li><b>subjects</b><span>Courses and their folders</span></li>
      <li><b>indexing</b><span>What needs reading again</span></li>
      <li><b>retrieval</b><span>Search and page lookups</span></li>
      <li><b>jobs</b><span>The queue and its history</span></li>
      <li><b>grounding</b><span>Evidence, topic maps and questions</span></li>
      <li><b>runs</b><span>Agent runs, each with its own run key</span></li>
      <li><b>practice</b><span>Tests, answers and mastery</span></li>
      <li><b>sharing</b><span>Export and import</span></li>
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
            href="https://github.com/paulhondola/groundly/blob/d89539b5ad5e61ee558d8f5f6a79fa4b021417c1/pyproject.toml"
            >pyproject.toml</a
          >, where the rule also lists the modules built by then.
        </p>
      </div>
    </div>
  </div>
</section>

<style src="./Modules.css"></style>
