<script lang="ts">
  import AgentCalls from "#lib/activity/AgentCalls.svelte";
  import CopyField from "#lib/components/CopyField.svelte";
  import JobsPanel from "#lib/jobs/JobsPanel.svelte";
  import { theme, type Mode } from "#lib/theme.svelte.js";

  const APPEARANCE: [Mode, string][] = [
    ["system", "Computer's setting"],
    ["dark", "Dark"],
    ["light", "Light"],
  ];
</script>

<svelte:head><title>Settings · Groundly</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-10 p-4 sm:p-8">
  <header class="flex flex-col gap-2">
    <a href="/" class="self-start text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground md:hidden">
      Courses
    </a>
    <h1 class="text-xl font-semibold">Settings</h1>
  </header>

  <section class="flex flex-col gap-3" aria-labelledby="connect">
    <h2 id="connect" class="text-sm font-semibold">Connect your agent</h2>
    <p class="text-sm text-muted-foreground">
      Run this in a terminal. It adds Groundly's skills and prints how to connect Claude Code, Codex
      and Antigravity.
    </p>
    <CopyField text="groundly skill install" label="Command to connect your agent" />
  </section>

  <fieldset>
    <legend class="mb-3 text-sm font-semibold">Appearance</legend>
    <div class="flex flex-wrap gap-x-6">
      {#each APPEARANCE as [mode, name] (mode)}
        <label class="flex min-h-9 cursor-pointer items-center gap-2 text-sm">
          <input
            type="radio"
            name="appearance"
            class="size-4 accent-primary"
            checked={theme.mode === mode}
            onchange={() => theme.set(mode)}
          />
          {name}
        </label>
      {/each}
    </div>
  </fieldset>

  <section class="flex flex-col gap-3" aria-labelledby="activity">
    <h2 id="activity" class="text-sm font-semibold">Activity</h2>
    <div class="flex flex-col gap-2">
      <h3 class="text-sm font-medium text-muted-foreground">Agents</h3>
      <AgentCalls />
    </div>
    <div class="mt-3 flex flex-col gap-2">
      <h3 class="text-sm font-medium text-muted-foreground">Jobs</h3>
      <JobsPanel />
    </div>
  </section>
</main>
