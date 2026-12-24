/* Every object, by its id. Only /swarm and tests import this: a page imports the objects it shows. */
import type { AgentId, SwarmObject } from "./dots.ts";
import { orb } from "./objects/orb.ts";
import { book } from "./objects/book.ts";
import { rows } from "./objects/rows.ts";
import { connectPlug } from "./objects/connect-plug.ts";
import { map } from "./objects/map.ts";
import { question } from "./objects/question.ts";
import { check } from "./objects/check.ts";
import { sandboxDome } from "./objects/sandbox-dome.ts";
import { boxes } from "./objects/boxes.ts";
import { agentPlay } from "./objects/agent-play.ts";
import { phoneLink } from "./objects/phone-link.ts";
import { shareCopies } from "./objects/share-copies.ts";
import { pipeline } from "./objects/pipeline.ts";
import { scan } from "./objects/scan.ts";
import { memory } from "./objects/memory.ts";

export const OBJECTS: Record<string, SwarmObject> = {
  orb,
  book,
  rows,
  "connect-plug": connectPlug,
  map,
  question,
  check,
  "sandbox-dome": sandboxDome,
  boxes,
  "agent-play": agentPlay,
  "phone-link": phoneLink,
  "share-copies": shareCopies,
  pipeline,
  scan,
  memory,
};

export const AGENTS: Record<AgentId, string> = {
  orb: "Orb",
  terminal: "Terminal",
  helper: "Helper",
};
