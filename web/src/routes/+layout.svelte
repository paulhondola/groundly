<script lang="ts">
  import { onMount } from "svelte";

  import "../app.css";

  let { children } = $props();

  // A reload or Back puts the page in place first. Scrolling is smooth only after that.
  onMount(() => document.documentElement.classList.add("settled"));
</script>

{@render children()}
