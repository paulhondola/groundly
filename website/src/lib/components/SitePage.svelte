<script lang="ts">
  import type { Snippet } from "svelte";

  import Footer from "./Footer.svelte";
  import TopBar from "./TopBar.svelte";

  type Props = {
    current: "study" | "research" | "engineering";
    title: string;
    description: string;
    social?: string; // og:description, where it isn't the description: only Study's differs
    children: Snippet;
  };

  let { current, title, description, social, children }: Props = $props();

  // Where the site is published, whatever address this copy is served from.
  const SITE = "https://paulhondola.github.io/groundly/";
  const url = $derived(SITE + (current === "study" ? "" : `${current}.html`));
</script>

<svelte:head>
  <title>{title}</title>
  <meta name="description" content={description} />
  <link rel="canonical" href={url} />
  <link rel="describedby" href="{SITE}llms.txt" />
  <meta property="og:url" content={url} />
  <meta property="og:type" content="website" />
  <meta property="og:title" content={title} />
  <meta property="og:description" content={social ?? description} />
</svelte:head>

<TopBar {current} />
<main id={current === "study" ? "top" : undefined}>
  {@render children()}
</main>
<Footer {current} />
