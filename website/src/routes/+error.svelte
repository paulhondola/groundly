<!-- What 404.html shows. A wrong address may be nested, so the link is not a relative one. -->
<script lang="ts">
  import { resolve } from "$app/paths";
</script>

<svelte:head>
  <title>Groundly: page not found</title>
</svelte:head>

<main class="band">
  <div class="in">
    <h1>Page not found</h1>
    <p class="lead"><a href={resolve("/")} rel="external">Go to the study page</a></p>
  </div>
</main>
