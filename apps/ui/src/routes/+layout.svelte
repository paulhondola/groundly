<script lang="ts">
  import "../app.css";
  import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
  import { onMount } from "svelte";
  import { MediaQuery } from "svelte/reactivity";
  import { beforeNavigate } from "$app/navigation";
  import { onUnreachable } from "#lib/api/client.js";
  import Sidebar from "#lib/courses/Sidebar.svelte";
  import { followEvents } from "#lib/events/stream.js";
  import { enter } from "#lib/runs/visit.svelte.js";
  import NotRunning from "#lib/status/NotRunning.svelte";
  import { readStatus } from "#lib/status/queries.js";
  import { theme } from "#lib/theme.svelte.js";

  let { children } = $props();
  // "always": Groundly is on this computer, so no request waits for the browser to be online.
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, networkMode: "always" },
      mutations: { networkMode: "always" },
    },
  });
  // Below this there is no sidebar: `/` lists the courses, and each page links back to it.
  const wide = new MediaQuery("min-width: 768px");
  // Nothing announces what an agent changes from its own chat, a removed course or a new title.
  // The job list is read exactly: a job's details are only read where they are shown.
  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ["subjects"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"], exact: true });
    void readStatus(queryClient);
  }
  onMount(() => theme.follow());
  onMount(() => followEvents(queryClient));
  // A failed action says Core is gone even while the stream still looks open.
  onMount(() => onUnreachable(() => void readStatus(queryClient)));
  enter();
  // A change of the query string alone is the same visit.
  beforeNavigate(({ from, to }) => {
    if (from?.url.pathname !== to?.url.pathname) enter();
  });
</script>

<svelte:window onfocus={refresh} />

<QueryClientProvider client={queryClient}>
  <!-- The page keeps its place here whatever the sidebar does, so it is never remounted. -->
  <div class="flex items-start">
    {#if wide.current}<Sidebar />{/if}
    <div class="min-w-0 flex-1">
      <NotRunning />
      {@render children()}
    </div>
  </div>
</QueryClientProvider>
