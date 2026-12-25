<script lang="ts">
  import type { LayoutProps } from "./$types.js";

  let { params, children }: LayoutProps = $props();
</script>

<!-- One subject's filter, selection and search never carry over to another. -->
{#key params.subject}
  {@render children()}
{/key}
