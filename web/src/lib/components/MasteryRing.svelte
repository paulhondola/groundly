<script lang="ts">
  interface Props {
    /** 0..1 */
    ratio: number;
    size?: number;
    label: string;
    /** False draws the map legend's "not tested" shape: a hollow, dashed ring. */
    tested?: boolean;
  }

  let { ratio, size = 40, label, tested = true }: Props = $props();

  // r = 15 in a 36 box: circumference ≈ 94.2.
  const CIRCUMFERENCE = 2 * Math.PI * 15;
  const filled = $derived(Math.max(0, Math.min(1, ratio)) * CIRCUMFERENCE);
</script>

<!-- The only progress shape on the page. -->
<svg width={size} height={size} viewBox="0 0 36 36" role="img" aria-label={label} class="shrink-0">
  <title>{label}</title>
  {#if tested}
    <circle cx="18" cy="18" r="15" fill="none" stroke="var(--border)" stroke-width="3.5" />
  {:else}
    <circle cx="18" cy="18" r="15" fill="none" stroke="var(--status-empty)" stroke-width="1.5" stroke-dasharray="3 3.3" />
  {/if}
  {#if filled > 0}
    <circle
      cx="18"
      cy="18"
      r="15"
      fill="none"
      stroke="var(--status-mastered)"
      stroke-width="3.5"
      stroke-linecap="round"
      stroke-dasharray={`${filled} ${CIRCUMFERENCE}`}
      transform="rotate(-90 18 18)"
    />
  {/if}
</svg>
