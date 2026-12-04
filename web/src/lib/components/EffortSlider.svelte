<script lang="ts">
  import { Slider } from "bits-ui";
  import { effortLabel } from "../run-selection.svelte";

  interface Props {
    /** Supported levels, lowest first; the provider's default sits before them as the first stop. */
    efforts: readonly string[];
    value: string | null;
    onchange: (effort: string | null) => void;
    /** Shown in place of the slider when there are no levels to choose. */
    emptyText: string;
  }

  let { efforts, value, onchange, emptyText }: Props = $props();
  const stops = $derived([null, ...efforts]);
  const index = $derived(Math.max(0, stops.indexOf(value)));
</script>

<div class="px-3 pt-2 pb-1">
  <div class="flex items-baseline justify-between text-sm">
    <span>Effort</span>
    <span class="text-muted-foreground" aria-hidden="true">{effortLabel(value)}</span>
  </div>
  {#if efforts.length}
    <Slider.Root
      type="single"
      min={0}
      max={stops.length - 1}
      step={1}
      value={index}
      onValueChange={(next) => onchange(stops[next] ?? null)}
      class="relative mt-1 flex h-8 w-full touch-none items-center select-none"
    >
      {#snippet children({ tickItems })}
        <span class="relative h-0.5 w-full rounded-full bg-border">
          <Slider.Range class="absolute h-full rounded-full bg-foreground" />
        </span>
        {#each tickItems as tick (tick.index)}
          <Slider.Tick
            index={tick.index}
            class="size-1.5 rounded-full bg-muted-foreground/50 data-[selected]:bg-foreground"
          />
        {/each}
        <Slider.Thumb
          index={0}
          aria-label="Effort"
          aria-valuetext={effortLabel(stops[index])}
          class="block size-[18px] rounded-full border-2 border-foreground bg-card transition-[left] duration-150 ease-out focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card focus-visible:outline-none motion-reduce:transition-none"
        />
      {/snippet}
    </Slider.Root>
    <div class="flex justify-between text-xs text-muted-foreground" aria-hidden="true">
      <span>Faster</span><span>Deeper</span>
    </div>
  {:else}
    <p class="pt-1 text-xs text-muted-foreground">{emptyText}</p>
  {/if}
</div>
