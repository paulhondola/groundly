<script lang="ts">
  import { useQueryClient } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { when } from "#lib/activity/words.js";
  import { api } from "#lib/api/client.js";
  import { message } from "#lib/api/errors.js";
  import type { components } from "#lib/api/schema.js";
  import { Button } from "#lib/components/ui/button/index.js";
  import { Input } from "#lib/components/ui/input/index.js";

  let { onqueued }: { onqueued?: (name: string) => void } = $props();

  const client = useQueryClient();
  const uid = $props.id();

  let path = $state("");
  let name = $state("");
  let found = $state<components["schemas"]["ImportInfo"] | null>(null);
  // The last look was refused, so another name may get past a course that can't be read.
  let blocked = $state(false);
  let failure = $state<string | null>(null);
  let started = $state<string | null>(null);
  let ticked = $state(false);
  let confirming = $state(false);
  let looking = $state(false);
  let sending = $state(false);
  // Raised by each request and by typing: only the answer to the newest question is shown.
  let latest = 0;

  let pathField = $state<HTMLInputElement | null>(null);
  let importButton = $state<HTMLElement | null>(null);
  let keepButton = $state<HTMLElement | null>(null);
  let confirmation = $state<HTMLElement | null>(null);
  let replaceBox = $state<HTMLInputElement | null>(null);
  let failureLine = $state<HTMLElement | null>(null);

  const taken = $derived(!!found?.exists && name === found.target);
  const closed = $derived(taken && !ticked);
  const busy = $derived(looking || sending);

  function changedName() {
    latest++;
    looking = ticked = confirming = false;
    failure = started = null;
  }

  function changedPath() {
    changedName();
    found = null;
    blocked = false;
    name = "";
  }

  /** A cause stands below the buttons, so it can be out of view. Call after any focus move. */
  async function reveal() {
    await tick();
    failureLine?.scrollIntoView({ block: "nearest" });
  }

  /** Asks what the bundle holds. False if a newer question was asked meanwhile. */
  async function look(as: string | null, keep: string | null = null) {
    const mine = ++latest;
    looking = true;
    ticked = confirming = false;
    failure = keep;
    started = null;
    const fallback = "could not read the bundle";
    try {
      const { data, error } = await api.POST("/api/import/info", {
        body: { path: path.trim(), name: as },
      });
      if (mine !== latest) return false;
      if (error) throw new Error(message(error, fallback));
      found = data;
      name = data.target;
      blocked = false;
    } catch (error) {
      if (mine !== latest) return false;
      failure = keep ?? message(error, fallback);
      // Refused before an import, a new name keeps what the bundle holds; a look drops it.
      if (keep === null && (as === null || !found)) {
        if (as === null) name = "";
        found = null;
        blocked = true;
      }
    }
    looking = false;
    void reveal();
    return true;
  }

  function show(event: SubmitEvent) {
    event.preventDefault();
    if (busy || !path.trim()) return;
    void look(blocked ? name.trim() || null : null);
  }

  async function press(event: SubmitEvent) {
    event.preventDefault();
    if (busy || confirming || closed || !found) return;
    if (name !== found.target) {
      // A name nobody asked about yet: ask first, and import nothing if it is taken.
      const asked = name;
      if (!(await look(asked)) || failure || found?.exists) return;
    }
    if (!taken) return void send(false);
    confirming = true;
    await tick();
    keepButton?.focus();
  }

  async function keepIt() {
    // Once sent, the deletion can't be taken back.
    if (sending) return;
    confirming = false;
    await tick();
    importButton?.focus();
  }

  async function send(replace: boolean) {
    if (busy || !found) return;
    const target = found.target;
    const sentPath = path.trim();
    const mine = ++latest;
    // Taken now: the call is made even if the form is gone when the reply comes.
    const done = onqueued;
    // Taken now: asking again removes the confirmation, and the focus with it.
    const held = !!confirmation?.contains(document.activeElement);
    sending = true;
    failure = started = null;
    const fallback = "could not start the import";
    try {
      const { error } = await api.POST("/api/import", {
        body: { path: sentPath, name: target, replace },
      });
      if (error) throw new Error(message(error, fallback));
      done?.(target);
      if (mine === latest) {
        changedPath();
        path = "";
        // With `done` the focus is its business: it closes the dialog.
        if (!done) pathField?.focus();
      }
      if (!done) started = target;
      void client.invalidateQueries({ queryKey: ["jobs"], exact: true });
    } catch (error) {
      // A refusal is always said; the bundle is asked about again only if nothing was typed.
      const cause = message(error, fallback);
      if (mine === latest) {
        const asked = look(target, cause);
        // Import takes the focus before the dialog gives it to Close, where Enter would close it.
        if (held) {
          await tick();
          importButton?.focus();
        }
        await asked;
      } else failure = cause;
    }
    sending = false;
    // Import can't be used until the box is ticked again, and the box is disabled while sending.
    if (held && closed) {
      await tick();
      if (document.activeElement === importButton) replaceBox?.focus();
    }
    void reveal();
  }

  const counted = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
</script>

<div class="flex flex-col gap-3 [overflow-wrap:anywhere]">
  <form class="flex flex-col gap-2" onsubmit={show}>
    <label class="flex flex-col gap-1">
      Path of the bundle
      <Input
        bind:ref={pathField}
        bind:value={path}
        oninput={changedPath}
        autocomplete="off"
        autocapitalize="none"
        autocorrect="off"
        spellcheck={false}
        aria-describedby="{uid}-hint"
      />
    </label>
    <p id="{uid}-hint" class="text-muted-foreground">
      In Finder, select the file and press Option-Command-C to copy its path.
    </p>
    {#if blocked}
      {@render nameField()}
    {/if}
    <!-- aria-disabled, so the button that was pressed keeps the focus. -->
    <Button
      type="submit"
      variant="outline"
      size="sm"
      class="self-start aria-disabled:opacity-50"
      aria-disabled={busy}
    >
      Show what it holds
    </Button>
  </form>

  {#if found}
    <form class="flex flex-col gap-2" onsubmit={press}>
      <p><span class="font-medium">{found.title || found.subject}</span> ({found.subject})</p>
      <ul class="list-disc pl-5 tabular-nums">
        <li>{counted(found.files, "file")}</li>
        <li>{counted(found.passages, "passage")}</li>
        <li>{counted(found.topics, "topic")}</li>
        <li>{counted(found.questions, "question")}</li>
      </ul>
      <p>
        {found.parts.includes("materials")
          ? "The course files are in it."
          : "Without the course files, citations open no page."}
      </p>
      {#if !found.parts.includes("index")}
        <p>It holds only files. After the import, read the folder again on the course's Material tab.</p>
      {/if}
      <p class="text-muted-foreground">
        Written {when(found.written_at)} by Groundly {found.groundly_version}.
      </p>
      {@render nameField()}
      {#if taken}
        <p>{found.target} is already here. Give another name, or replace it.</p>
        <label class="flex items-center gap-2">
          <input
            bind:this={replaceBox}
            type="checkbox"
            class="size-4 shrink-0 accent-primary"
            bind:checked={ticked}
            disabled={sending}
            onchange={() => (confirming = false)}
            aria-describedby="{uid}-deleted"
          />
          Replace {found.target}
        </label>
        <p id="{uid}-deleted" class="text-muted-foreground">
          Its index, topic map, {counted(found.existing_questions, "question")}, test history and
          copied files on this computer are deleted. Linked folders are not touched.
        </p>
      {/if}
      {#if confirming}
        <p id="{uid}-confirm" class="font-medium">Delete the present {found.target} and import? This can't be undone.</p>
        <div bind:this={confirmation} class="flex flex-wrap gap-2">
          <Button
            variant="destructive"
            size="sm"
            class="aria-disabled:opacity-50"
            aria-disabled={busy}
            onclick={() => send(true)}
          >
            Delete and import
          </Button>
          <Button
            bind:ref={keepButton}
            variant="outline"
            size="sm"
            class="aria-disabled:opacity-50"
            aria-disabled={busy}
            aria-describedby="{uid}-confirm"
            onclick={keepIt}
          >
            Keep it
          </Button>
        </div>
      {:else}
        <Button
          bind:ref={importButton}
          type="submit"
          size="sm"
          class="self-start aria-disabled:opacity-50"
          aria-disabled={busy || closed}
        >
          Import
        </Button>
      {/if}
    </form>
  {/if}

  {#if failure}
    <p bind:this={failureLine} class="text-destructive" role="alert">{failure}</p>
  {/if}
  <p role="status">
    {#if started}The import of {started} was started. The sidebar shows how it goes.{/if}
  </p>
</div>

{#snippet nameField()}
  <label class="flex flex-col gap-1">
    Name on this computer
    <Input
      bind:value={name}
      oninput={changedName}
      autocomplete="off"
      autocapitalize="none"
      autocorrect="off"
      spellcheck={false}
    />
  </label>
{/snippet}
