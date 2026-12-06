<script lang="ts">
  import type { RunSelection } from "../../api/client";
  import ProviderMark from "../ProviderMark.svelte";

  interface Props {
    provider: RunSelection["provider"];
    size?: number;
  }

  let { provider: initialProvider, size = 16 }: Props = $props();
  // svelte-ignore state_referenced_locally
  let provider = $state<RunSelection["provider"]>(initialProvider);

  export function setProvider(next: RunSelection["provider"]): void {
    provider = next;
  }
</script>

<ProviderMark {provider} {size} />
