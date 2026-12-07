<script lang="ts">
  import { Aperture, Asterisk, Bot, Sparkles } from "@lucide/svelte";
  import type { RunSelection } from "../api/client";

  interface Props {
    provider: RunSelection["provider"];
    size?: number;
  }

  const BUNDLED_MARKS = new Set(["claude", "codex", "agy"]);

  let { provider, size = 16 }: Props = $props();
  // Bundled marks are single-colour black SVGs, inverted in dark mode; new IDs render a generic icon with zero fetch.
  let failed = $state(false);
  const hasBundledMark = $derived(BUNDLED_MARKS.has(provider));

  $effect(() => {
    void provider;
    failed = false;
  });
</script>

{#if !hasBundledMark}
  <Bot {size} class="shrink-0" aria-hidden="true" />
{:else if failed}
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
