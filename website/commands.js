/* The command block that ends every page */
{
  const commands = [
    "uv tool install groundly",
    "groundly start",
    "groundly index apd ~/Courses/parallel-algorithms",
    "claude mcp add --scope user groundly -- groundly mcp",
    "groundly skill install",
  ];
  const list = document.querySelector("#cmds");
  for (const text of commands) {
    const row = document.createElement("li"),
      code = document.createElement("code"),
      copy = document.createElement("button");
    code.textContent = text;
    copy.textContent = "Copy";
    copy.setAttribute("aria-label", "Copy: " + text);
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(text);
        copy.textContent = "Copied";
      } catch {
        getSelection().selectAllChildren(code);
        copy.textContent = "Selected";
      }
      setTimeout(() => (copy.textContent = "Copy"), 1600);
    };
    row.append(code, copy);
    list.append(row);
  }
}
