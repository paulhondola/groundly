<!-- What 404.html shows, and what replaces a page when one of its scripts can't be loaded. A wrong address may be nested, so the link is not a relative one. -->
<script lang="ts">
  import { resolve } from "$app/paths";
  import { page } from "$app/state";

  const missing = $derived(page.status === 404);
</script>

<svelte:head>
  <title>Groundly: {missing ? "page not found" : "page didn’t load"}</title>
</svelte:head>

<main class="band">
  <div class="in">
    {#if missing}
      <h1>Page not found</h1>
      <p class="lead"><a href={resolve("/")} rel="external">Go to the study page</a></p>
    {:else}
      <h1>This page didn’t finish loading</h1>
      <p class="lead">Part of it couldn’t be loaded. Check your connection, then try again.</p>
      <div class="row mt-[26px]">
        <button class="solid" type="button" onclick={() => location.reload()}
          >Reload the page</button
        ><a class="btn" href={resolve("/")} rel="external">Go to the study page</a>
      </div>
    {/if}
  </div>
</main>
