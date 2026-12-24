<script lang="ts">
  type Props = { current: "study" | "research" | "engineering" };

  let { current }: Props = $props();

  const PAGES = [
    { id: "study", href: "index.html", name: "Study" },
    { id: "research", href: "research.html", name: "Research" },
    { id: "engineering", href: "engineering.html", name: "Engineering" },
  ];
</script>

<footer class="band border-t border-[#1d232b] py-9 text-[15px] text-mute">
  <div class="in">
    <span
      >Groundly is Paul Hondola’s bachelor thesis project at Universitatea Politehnica Timișoara. MIT
      licence.</span
    ><span
      >{#each PAGES.filter((page) => page.id !== current) as page (page.id)}<a
          href={page.href}
          rel="external">{page.name}</a
        >{" \u00a0 "}{/each}<a href="https://github.com/paulhondola/groundly">GitHub</a></span
    >
  </div>
</footer>

<style>
  .in {
    display: flex;
    flex-wrap: wrap;
    gap: 12px 40px;
    justify-content: space-between;
  }
  /* A thumb's height. Padding on inline text moves nothing around it. */
  a {
    padding-block: 13px;
  }
</style>
