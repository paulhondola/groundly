<script lang="ts">
  import SubjectList from "#lib/subjects/SubjectList.svelte";
</script>

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-8">
  <header class="flex items-center gap-3">
    <img src="/groundly-mark-light.svg" alt="" class="size-8 dark:hidden" />
    <img src="/groundly-mark-dark.svg" alt="" class="hidden size-8 dark:block" />
    <h1 class="text-xl font-semibold">Groundly</h1>
    <a href="/settings" class="ml-auto text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">Settings</a>
  </header>

  <SubjectList />
</main>
