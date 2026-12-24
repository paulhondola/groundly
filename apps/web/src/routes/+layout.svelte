<script lang="ts">
  import "../app.css";
  import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
  import { onMount } from "svelte";
  import { beforeNavigate } from "$app/navigation";
  import { followEvents } from "#lib/events/stream.js";
  import { enter } from "#lib/runs/visit.svelte.js";
  import { theme } from "#lib/theme.svelte.js";

  let { children } = $props();
  // "always": Groundly is on this computer, so no request waits for the browser to be online.
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, networkMode: "always" },
      mutations: { networkMode: "always" },
    },
  });
  onMount(() => theme.follow());
  onMount(() => followEvents(queryClient));
  enter();
  // A change of the query string alone is the same visit.
  beforeNavigate(({ from, to }) => {
    if (from?.url.pathname !== to?.url.pathname) enter();
  });
</script>

<QueryClientProvider client={queryClient}>
  {@render children()}
</QueryClientProvider>
