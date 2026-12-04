<script lang="ts">
  import { Bot, Check, ChevronDown } from "@lucide/svelte";
  import { Popover } from "bits-ui";
  import type { RunKind, RunSelection } from "../api/client";
  import { providerLabel, runSelection, selectionLabel } from "../run-selection.svelte";
  import { runStore } from "../run.svelte";
  import EffortSlider from "./EffortSlider.svelte";
  import ProviderMark from "./ProviderMark.svelte";
  import Button from "./ui/Button.svelte";

  interface Props {
    subject: string;
    kind: RunKind;
    topicId?: number;
    label: string;
    scopeLabel?: string;
  }

  let { subject, kind, topicId, label, scopeLabel }: Props = $props();
  let open = $state(false);
  let pending = $state(false);
  let launching = $state(false);

  const position = $derived(runStore.chorePosition(kind, subject, topicId ?? null));
  const blocked = $derived(launching || position !== null);
  const buttonLabel = $derived(
    position === "running" ? "Working…" : position !== null ? "Waiting · " + ordinal(position) : label,
  );

  function ordinal(n: number): string {
    const teen = n % 100 >= 11 && n % 100 <= 13;
    const suffix = teen ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
    return n + suffix;
  }

  const selection = $derived(runSelection.current);
  const provider = $derived(runStore.providers.find((item) => item.id === selection?.provider));
  const model = $derived(provider?.models?.find((item) => item.id === selection?.model));
  const defaultModel = $derived(
    provider?.models?.find((item) => item.id === provider?.default_model),
  );
  const efforts = $derived((selection?.model ? model : defaultModel)?.efforts ?? []);
  const effortLevel = $derived(
    selection?.effort ? Math.ceil(((efforts.indexOf(selection.effort) + 1) / efforts.length) * 4) : 0,
  );
  const problem = $derived(runSelection.issue(runStore.providers));
  const problemText: Record<string, string> = {
    provider_unavailable: "The selected provider is unavailable. Choose another provider to run.",
    catalog_unavailable: "Model options could not be loaded. Refresh the list or choose provider defaults.",
    invalid_selection: "The saved model or effort is unavailable. Choose a supported setting.",
  };
  const needsChoice = new Set([
    "no_host", "incompatible_host", "provider_unavailable", "catalog_unavailable", "invalid_selection",
  ]);
  const rowClass = "flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-sm hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

  function setOpen(next: boolean) {
    open = next;
    if (next && !selection && runStore.providers[0]) {
      runSelection.selectProvider(runStore.providers[0].id);
    }
    if (!next) pending = false;
  }

  function moveFocus(event: KeyboardEvent) {
    const directions: Record<string, number> = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };
    const direction = directions[event.key];
    if (!direction || !(event.currentTarget instanceof HTMLButtonElement)) return;
    const options = Array.from(
      event.currentTarget.parentElement?.querySelectorAll("button") ?? [],
    );
    const index = options.indexOf(event.currentTarget);
    if (index < 0) return;
    event.preventDefault();
    options[(index + direction + options.length) % options.length]?.focus();
  }

  async function launch() {
    if (blocked) return;
    if (!selection || problem) {
      pending = true;
      setOpen(true);
      return;
    }
    const requested = { ...selection };
    setOpen(false);
    launching = true;
    const started = await runStore.start(subject, { kind, topic_id: topicId, selection: requested });
    launching = false;
    if (started?.selection) {
      runSelection.rememberLaunch(started.selection);
    } else if (runStore.startError && needsChoice.has(runStore.startError)) {
      await runStore.attach();
      pending = true;
      setOpen(true);
    }
  }

  function primary() {
    if (!runSelection.configured || problem) {
      pending = true;
      setOpen(true);
      return;
    }
    void launch();
  }
</script>

<!-- One split control: the run, then the agent it runs on (mark and effort bars; the model is in the name). -->
<div class="inline-flex max-w-full min-w-0">
  <Button disabled={blocked} onclick={primary} class="rounded-r-none">{buttonLabel}</Button>
  <Popover.Root {open} onOpenChange={setOpen}>
    <Popover.Trigger
      class="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-r-[10px] border border-border bg-background pr-2 pl-2.5 text-sm hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background focus-visible:outline-none"
      aria-label={selection ? "Agent configuration: " + selectionLabel(selection, provider) : "Choose agent"}
      title={selection ? selectionLabel(selection, provider) : "Choose agent"}
    >
      {#if selection}
        <ProviderMark provider={selection.provider} />
        <span class="flex h-3 items-end gap-[2px]" aria-hidden="true">
          {#each [1, 2, 3, 4] as bar (bar)}
            <span
              class="w-[3px] rounded-[1px] {bar <= effortLevel ? 'bg-foreground' : 'bg-muted-foreground/35'}"
              style:height="{bar * 2 + 4}px"
            ></span>
          {/each}
        </span>
      {:else}
        <Bot size={16} class="shrink-0 text-muted-foreground" aria-hidden="true" />
      {/if}
      <ChevronDown size={14} class="shrink-0 text-muted-foreground" aria-hidden="true" />
    </Popover.Trigger>
    <Popover.Portal>
      <Popover.Content
        align="end"
        sideOffset={8}
        collisionPadding={12}
        aria-label="Agent configuration"
        class="z-50 w-80 max-w-[calc(100vw-24px)] rounded-[14px] border border-border bg-card p-2 text-card-foreground shadow-xl"
      >
        {#if pending}
          <div class="px-3 pt-2 pb-2">
            <p class="text-sm font-medium">{label}</p>
            <p class="text-xs break-words text-muted-foreground">{scopeLabel ?? subject}</p>
          </div>
        {/if}
        {#if runStore.providers.length > 1 || (selection && !provider)}
          <div class="flex gap-1 rounded-[10px] bg-muted p-1" role="group" aria-label="Providers">
            {#each runStore.providers as entry (entry.id)}
              <button
                type="button"
                class="flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg text-sm text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-sm"
                aria-pressed={selection?.provider === entry.id}
                onclick={() => runSelection.selectProvider(entry.id)}
                onkeydown={moveFocus}
              >
                <ProviderMark provider={entry.id} size={14} />{entry.label}
              </button>
            {/each}
          </div>
        {:else if provider}
          <div class="flex items-center gap-2 px-3 py-1.5 text-sm">
            <ProviderMark provider={provider.id} size={14} />{provider.label}
          </div>
        {/if}
        {#if selection && !provider}
          <p class="px-3 pt-2 text-xs text-muted-foreground">
            {providerLabel(selection.provider)} isn't available on this machine.
          </p>
        {/if}
        {#if provider}
          <div class="mt-1 max-h-[min(14rem,40vh)] overflow-y-auto" role="group" aria-label="Models">
            <button type="button" class={rowClass} aria-pressed={selection?.model === null}
              onclick={() => runSelection.selectModel(null, defaultModel?.efforts ?? [])} onkeydown={moveFocus}>
              Provider default
              {#if selection?.model === null}<Check size={15} aria-hidden="true" />{/if}
            </button>
            {#each provider.models ?? [] as entry (entry.id)}
              <button type="button" class={rowClass} aria-pressed={selection?.model === entry.id}
                onclick={() => runSelection.selectModel(entry.id, entry.efforts)} onkeydown={moveFocus}>
                {entry.label}
                {#if selection?.model === entry.id}<Check size={15} aria-hidden="true" />{/if}
              </button>
            {/each}
          </div>
          {#if provider.models !== null}
            <div class="mt-1 border-t border-border pt-1">
              <EffortSlider
                {efforts}
                value={selection?.effort ?? null}
                onchange={(effort) => runSelection.selectEffort(effort)}
                emptyText={model
                  ? model.label + " has no effort setting."
                  : "Choose a model to set its effort."}
              />
            </div>
          {/if}
        {/if}
        {#if problem && problemText[problem]}
          <p class="px-3 py-2 text-xs text-muted-foreground" role="status">{problemText[problem]}</p>
          {#if problem === "catalog_unavailable"}
            <Button size="sm" variant="ghost" onclick={() => void runStore.attach()}>Refresh models</Button>
          {/if}
        {/if}
        {#if pending}
          <div class="mt-1 flex justify-end border-t border-border px-2 pt-2">
            <Button size="sm" disabled={problem !== null || blocked} onclick={() => void launch()}>Run</Button>
          </div>
        {/if}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>
</div>
