<script lang="ts">
  import "../app.css";
  import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
  import { onMount } from "svelte";
  import { beforeNavigate } from "$app/navigation";
  import { followEvents } from "#lib/events/stream.js";
  import { enter } from "#lib/runs/visit.svelte.js";

  let { children } = $props();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  onMount(() => followEvents(queryClient));
  enter();
  beforeNavigate(enter);
</script>

<QueryClientProvider client={queryClient}>
  {@render children()}
</QueryClientProvider>
