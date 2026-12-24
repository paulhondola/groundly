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
  // What share.png shows, one picture for every page.
  const IMAGE =
    "Groundly: practice questions from your own lectures, each traceable to the exact slide. Beside it, an open book drawn in dots.";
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
  <meta property="og:image" content="{SITE}share.png" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta property="og:image:alt" content={IMAGE} />
  <meta name="twitter:card" content="summary_large_image" />
</svelte:head>

<TopBar {current} />
<main id={current === "study" ? "top" : undefined}>
  {@render children()}
</main>
<Footer {current} />
