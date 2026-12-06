<script lang="ts">
  import { Aperture, Asterisk, Sparkles } from "@lucide/svelte";
  import type { RunSelection } from "../api/client";

  interface Props {
    provider: RunSelection["provider"];
    size?: number;
  }

  let { provider, size = 16 }: Props = $props();
  // The marks are single-colour black SVGs, inverted in dark mode; a generic glyph stands in until they are installed.
  let failed = $state(false);

  $effect(() => {
    void provider;
    failed = false;
  });
</script>

{#if failed}
  {#if provider === "claude"}
    <Asterisk {size} class="shrink-0" aria-hidden="true" />
  {:else if provider === "agy"}
    <Sparkles {size} class="shrink-0" aria-hidden="true" />
  {:else}
    <Aperture {size} class="shrink-0" aria-hidden="true" />
  {/if}
{:else}
  <img
    src={"/static/providers/" + provider + ".svg"}
    alt=""
    width={size}
    height={size}
    class="shrink-0 dark:invert"
    onerror={() => (failed = true)}
  />
{/if}
