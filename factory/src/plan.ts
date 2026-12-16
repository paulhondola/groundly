export interface Task {
  number: number;
  title: string;
  marks: boolean[];
}

export interface Plan {
  body: string;
  tasks: Task[];
  stray: number;
}

// Splits a plan into its numbered tasks. `body` has every box unticked, so two
// versions of a plan have the same body exactly when only progress differs.
export function parsePlan(text: string): Plan {
  let fence = "";
  let task: Task | null = null;
  let stray = 0;
  const tasks: Task[] = [];
  const body = text.split("\n").map((line) => {
    const marker = line.match(/^\s*(`{3,}|~{3,})/);
    if (marker) {
      const [, ticks = ""] = marker;
      if (!fence) fence = ticks;
      else if (line.trim().startsWith(fence) && line.trim() === ticks) fence = "";
      return line;
    }
    if (fence) return line;
    const heading = line.match(/^### Task (\d+)\b[:\s—–-]*(.*)$/);
    if (heading) {
      task = { number: Number(heading[1]), title: (heading[2] ?? "").trim(), marks: [] };
      tasks.push(task);
    } else if (/^##? /.test(line)) {
      task = null;
    }
    return line.replace(/^(\s*[-*+] \[)([ xX])(\]\s)/, (_, before: string, mark: string, after: string) => {
      if (task) task.marks.push(mark !== " ");
      else stray++;
      return before + " " + after;
    });
  }).join("\n");
  return { body, tasks, stray };
}
