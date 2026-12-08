<script lang="ts">
  import { cn } from "./ui/utils";

  interface Props {
    text: string;
    label?: string;
    compact?: boolean;
    class?: string;
  }

  let { text, label = "Copy", compact = false, class: className = "" }: Props = $props();

  let copied = $state(false);
  let selected = $state(false);
  let codeEl = $state<HTMLElement | null>(null);
  let timer: ReturnType<typeof setTimeout> | null = null;

  $effect(() => () => {
    if (timer !== null) clearTimeout(timer);
  });

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // No clipboard API over plain HTTP (a paired phone): select the text for the browser's own copy.
      const selection = window.getSelection();
      if (codeEl && selection) {
        const range = document.createRange();
        range.selectNodeContents(codeEl);
        selection.removeAllRanges();
        selection.addRange(range);
        selected = true;
      }
      return;
    }
    copied = true;
    if (timer !== null) clearTimeout(timer);
    timer = setTimeout(() => {
      copied = false;
      timer = null;
    }, 2000);
  }
</script>

<div
  class={cn(
    "flex items-center border border-border bg-background",
    compact ? "gap-1.5 rounded-lg py-1.5 pr-1.5 pl-2.5" : "gap-2 rounded-[10px] py-2 pr-2 pl-3",
    className,
  )}
>
  <code
    bind:this={codeEl}
    class={cn(
      "min-w-0 flex-1 font-mono wrap-anywhere text-foreground/85 select-all",
      compact ? "text-[11px] leading-snug" : "text-xs",
    )}
  >{text}</code>
  <button
    type="button"
    aria-live="polite"
    onclick={() => void copy()}
    class={cn(
      "shrink-0 bg-secondary text-secondary-foreground hover:bg-secondary/70 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
      compact ? "h-7 rounded-md px-2 text-[11px]" : "h-8 rounded-lg px-2.5 text-xs",
    )}
  >
    {copied ? "Copied" : selected ? "Selected, copy it" : label}
  </button>
</div>
