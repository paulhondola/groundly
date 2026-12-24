<script lang="ts">
  import { PAGES, type PageId } from "#lib/pages.ts";
  import { REPO } from "#lib/source.ts";

  type Props = { current: PageId };

  let { current }: Props = $props();
</script>

<footer class="band border-t border-frame py-9 text-[15px] text-mute">
  <div class="in">
    <span
      >Groundly is Paul Hondola’s bachelor thesis project at Universitatea Politehnica Timișoara. MIT
      licence.</span
    ><span
      >{#each Object.entries(PAGES).filter(([id]) => id !== current) as [id, page] (id)}<a
          href={page.href}
          rel="external">{page.name}</a
        >{" \u00a0 "}{/each}<a href={REPO}>GitHub</a></span
    >
  </div>
</footer>

<style src="./Footer.css"></style>
