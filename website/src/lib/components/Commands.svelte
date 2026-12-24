<script lang="ts">
  import { onDestroy } from "svelte";

  const COMMANDS = [
    "uv tool install groundly",
    "groundly start",
    "groundly index my-course ~/path/to/folder",
    "claude mcp add --scope user groundly -- groundly mcp",
    "groundly skill install",
  ];

  let said = $state<string[]>(COMMANDS.map(() => "Copy"));
  // What a screen reader hears after a press. Each press counts, so the same words are said again.
  let told = $state({ press: 0, text: "" });
  const timers = new Set<ReturnType<typeof setTimeout>>();
  onDestroy(() => timers.forEach(clearTimeout));

  async function copy(index: number, button: HTMLButtonElement) {
    const code = button.previousElementSibling!;
    try {
      // Throws too where there is no clipboard, as on a plain HTTP address.
      await navigator.clipboard.writeText(COMMANDS[index]);
      said[index] = "Copied";
      told = { press: told.press + 1, text: "Copied" };
    } catch {
      getSelection()!.selectAllChildren(code);
      said[index] = "Selected";
      told = {
        press: told.press + 1,
        text: "Not copied. The command is selected, so you can copy it yourself.",
      };
    }
    timers.add(setTimeout(() => (said[index] = "Copy"), 1600));
  }
</script>

<ol class="cmds" id="cmds">
  {#each COMMANDS as command, index (command)}
    <li>
      <code>{command}</code><button
        type="button"
        aria-label="Copy: {command}"
        onclick={(event) => copy(index, event.currentTarget)}>{said[index]}</button
      >
    </li>
  {/each}
</ol>
<p class="sr-only" role="status">
  {#key told.press}<span>{told.text}</span>{/key}
</p>

<style>
  .cmds {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  li {
    display: flex;
    align-items: center;
    gap: 12px;
    background: var(--color-panel);
    border: 1px solid var(--color-line);
    border-radius: 12px;
    padding: 8px 8px 8px 18px;
  }
  code {
    flex: 1;
    background: none;
    padding: 0;
    font-size: 15px;
    line-height: 1.5;
    padding-block: 6px;
    overflow-wrap: anywhere;
  }
  code::before {
    content: "$ ";
    color: var(--color-mute);
  }
  button {
    flex: none;
    font-size: 14px;
    padding: 8px 14px;
  }
  @media (scripting: none) {
    button {
      display: none;
    }
  }
</style>
