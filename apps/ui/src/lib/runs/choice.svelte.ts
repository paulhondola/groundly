/** The agent, model and effort the next run asks for: one choice for every course and chore, kept
 * by the browser for the next visit. It isn't study data. Labels are the agent's writing: text. */
import { read, write } from "#lib/storage.js";

export type Pick = { id: string; label: string };
/** A null is a default: the first agent that can run, and the agent's own model and effort. */
export type Choice = { agent: string | null; model: Pick | null; effort: Pick | null };

const KEY = "groundly:agent";

const isPick = (value: unknown): value is Pick =>
  typeof value === "object" &&
  value !== null &&
  typeof (value as Pick).id === "string" &&
  typeof (value as Pick).label === "string";

/** What the browser holds; text that can't be read as a choice counts as none. */
function stored(): Choice {
  try {
    const found = JSON.parse(read(KEY) ?? "") as Choice;
    const { agent, model, effort } = found;
    if (
      (agent === null || typeof agent === "string") &&
      (model === null || isPick(model)) &&
      (effort === null || isPick(effort))
    )
      return { agent, model, effort };
  } catch {
    // Nothing stored, or not JSON.
  }
  return { agent: null, model: null, effort: null };
}

let choice = $state.raw(stored());
let gone = $state<string | null>(null);

export const chosen = (): Choice => choice;

export function choose(next: Choice): void {
  choice = next;
  gone = null;
  write(KEY, JSON.stringify(next));
}

/** The words of a choice that was dropped because it is no longer offered. */
export const lostChoice = (): string | null => gone;

export const forgetLost = (): void => {
  gone = null;
};

/** Falls back to the default of `agent`, null when the agent itself is what was lost. */
export function lose(words: string, agent: string | null = choice.agent): void {
  choose({ agent, model: null, effort: null });
  gone = words;
}

/** A choice as the student saw it. */
export const wordsOf = (agent: string, { model, effort }: Choice): string =>
  [agent, model?.label, effort?.label].filter(Boolean).join(" · ");
