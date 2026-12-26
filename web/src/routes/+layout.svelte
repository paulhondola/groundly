<script lang="ts">
  import { onMount } from "svelte";

  import "../app.css";

  let { children } = $props();

  // A reload or Back puts the page in place first. Scrolling is smooth only after that.
  onMount(() => {
    document.documentElement.classList.add("settled");
    // Browsers look for a new build when they are idle, which the moving dots can put off for long.
    navigator.serviceWorker?.ready.then((worker) => worker.update()).catch(() => {});
  });
</script>

{@render children()}
