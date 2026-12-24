<script lang="ts">
  import type { components } from "#lib/api/schema.js";
  import { isPdf, materialHref } from "#lib/subjects/material.js";

  type OutlineNode = components["schemas"]["OutlineNode"];

  interface Props {
    subject: string;
    sources: OutlineNode[];
    /** Sources whose files Groundly copied, so an unavailable one has no folder to connect. */
    copied: string[];
  }

  let { subject, sources, copied }: Props = $props();

  function sortedChildren(children: OutlineNode[]): OutlineNode[] {
    return [...children].sort((a, b) => {
      const aFolder = a.kind === "folder" ? 0 : 1;
      const bFolder = b.kind === "folder" ? 0 : 1;
      if (aFolder !== bFolder) return aFolder - bFolder;
      return a.name < b.name ? -1 : a.name > b.name ? 1 : 0;
    });
  }

  function joinPath(prefix: string, name: string): string {
    return prefix ? `${prefix}/${name}` : name;
  }

  function formatPages(pages: number): string {
    return pages === 1 ? "1 page" : `${pages} pages`;
  }
</script>

{#snippet treeNodes(nodes: OutlineNode[], source: string, prefix: string)}
  {#each sortedChildren(nodes) as node (`${node.kind}:${node.name}`)}
    {#if node.kind === "folder"}
      {@const folderPath = joinPath(prefix, node.name)}
      <li>
        <details>
          <summary class="cursor-pointer py-0.5 text-sm font-medium select-none">
            {node.name}
          </summary>
          {#if node.children.length > 0}
            <ul class="mt-1 ml-4 flex flex-col gap-1 border-l pl-3">
              {@render treeNodes(node.children, source, folderPath)}
            </ul>
          {/if}
        </details>
      </li>
    {:else if node.kind === "file"}
      {@const relativePath = joinPath(prefix, node.name)}
      <li class="flex flex-wrap items-center gap-2 py-0.5 text-sm">
        {#if isPdf(node.name)}
          <a
            href={materialHref(subject, source, relativePath, null)}
            target="_blank"
            rel="noopener noreferrer"
            data-sveltekit-reload
            class="underline underline-offset-4 hover:opacity-75"
          >{node.name}</a>
        {:else}
          <span>{node.name}</span>
        {/if}
        {#if node.pages !== null && node.pages !== undefined}
          <span class="text-xs text-muted-foreground">{formatPages(node.pages)}</span>
        {/if}
        {#if node.status}
          <span class={node.status === "failed" ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
            {node.status}
          </span>
        {/if}
        {#if !node.available}
          <span class="rounded border border-destructive px-1 text-xs text-destructive">unavailable</span>
        {/if}
      </li>
    {/if}
  {/each}
{/snippet}

{#if sources.length === 0}
  <p class="text-sm text-muted-foreground">No sources linked.</p>
{:else}
  <ul class="flex flex-col gap-3">
    {#each sources as src (src.name)}
      <li class="rounded-md border bg-card p-3">
        <details open>
          <summary class="cursor-pointer font-medium select-none">
            <span>{src.name}</span>
            {#if !src.available}
              <span class="ml-2 rounded border border-destructive px-1 text-xs text-destructive">
                {copied.includes(src.name) ? "Files not included" : "unavailable"}
              </span>
            {/if}
          </summary>
          {#if src.children.length > 0}
            <ul class="mt-2 ml-4 flex flex-col gap-1 border-l pl-3">
              {@render treeNodes(src.children, src.name, "")}
            </ul>
          {:else}
            <p class="mt-2 ml-4 text-xs text-muted-foreground">No materials.</p>
          {/if}
        </details>
      </li>
    {/each}
  </ul>
{/if}
