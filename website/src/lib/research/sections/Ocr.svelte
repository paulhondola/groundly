<!-- Reading scanned pages: how many there are, how a reading is scored, and the engines. -->
<script lang="ts">
  import Census from "#lib/research/Census.svelte";
  import OcrDemo from "#lib/research/OcrDemo.svelte";
  import { TRIAL, TRIAL_NOTE } from "#lib/research/results.ts";
</script>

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
