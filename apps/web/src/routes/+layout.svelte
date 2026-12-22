<script lang="ts">
  import "../app.css";
  import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
  import { onMount } from "svelte";
  import { followEvents } from "#lib/events/stream.js";

  let { children } = $props();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  onMount(() => followEvents(queryClient));
</script>

<QueryClientProvider client={queryClient}>
  {@render children()}
</QueryClientProvider>
