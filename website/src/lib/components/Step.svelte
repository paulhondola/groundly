<!-- One screen of a scroll story. -->
<script lang="ts">
  import type { Snippet } from "svelte";

  type Props = { id?: string; children: Snippet };

  let { id, children }: Props = $props();
</script>

<section class="step band to-900:pb-[clamp(40px,8svh,80px)]" {id}>
  <div class="in">
    <div class="copy">
      {@render children()}
    </div>
  </div>
</section>

<style src="./Step.css"></style>
