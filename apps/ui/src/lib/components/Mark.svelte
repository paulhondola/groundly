<script lang="ts" module>
  export type Tone = "calm" | "live" | "waiting" | "news" | "trouble";
</script>

<script lang="ts">
  import Clock from "@lucide/svelte/icons/clock";

  interface Props {
    tone: Tone;
    /** The share of the course's topics that are mastered, 0 to 1. */
    mastered: number;
    /** On a test page: nothing moves and no news is shown. */
    still: boolean;
  }

  let { tone, mastered, still }: Props = $props();

  // The ring's circumference is 100, so a share is drawn as that many units of it.
  const R = 100 / (2 * Math.PI);
</script>

<!-- Decoration: the row's line says the same in words. -->
<span aria-hidden="true" class="relative flex size-5 shrink-0 items-center justify-center">
  {#if tone === "live"}
    <svg data-mark="dots" viewBox="0 0 20 20" class="size-5 fill-foreground">
      {#each [4, 10, 16] as cx, i (cx)}
        <circle
          {cx}
          cy="10"
          r="2.25"
          class={still ? "" : "animate-pulse motion-reduce:animate-none"}
          style:animation-delay={`${i * 200}ms`}
        />
      {/each}
    </svg>
  {:else if tone === "waiting"}
    <Clock data-mark="clock" class="size-5 text-muted-foreground" />
  {:else if tone === "trouble"}
    <svg data-mark="trouble" viewBox="0 0 20 20" class="size-5">
      <circle cx="10" cy="10" r="9" class="fill-destructive" />
      <path d="M10 5.5v5.5M10 14v.5" class="stroke-background" stroke-width="2.25" stroke-linecap="round" />
    </svg>
  {:else}
    <svg data-mark="ring" viewBox="0 0 36 36" class="size-5 -rotate-90 fill-none" stroke-width="4.5">
      <circle cx="18" cy="18" r={R} class="stroke-track" />
      {#if mastered > 0}
        <circle cx="18" cy="18" r={R} class="stroke-foreground" stroke-dasharray={`${mastered * 100} 100`} />
      {/if}
    </svg>
    {#if tone === "news" && !still}
      <span data-badge class="absolute -top-0.5 -right-0.5 size-2 rounded-full bg-foreground ring-2 ring-sidebar"></span>
    {/if}
  {/if}
</span>
