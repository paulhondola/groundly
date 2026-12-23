import { agent } from "../agents.ts";
import { ball, ring, fill, sheets, beads, arc, type SwarmObject, type Vec } from "../dots.ts";

export const connectBridge: SwarmObject = {
  span: 1.85,
  name: "Bridge",
  action: "Connect an agent",
  says: "claude mcp add --scope user groundly -- groundly mcp",
  pitch: 0.12,
  agent: true,
  build: (n, who) => {
    const L: Vec = [-1.12, 0, 0],
      A: Vec = [1.2, 0, 0],
      r = who === "orb" ? 0.44 : 0.5,
      a: Vec = [-0.5, 0.1, 0],
      b: Vec = [0.7, 0.1, 0];
    return fill([
      [0.38, ball(L, 0.66)],
      ...agent(who, A, r, 0.34),
      [0.15, sheets(arc(a, b, 0.24), 9, 0.11)],
      [0.09, beads(arc([0.7, -0.1, 0], [-0.5, -0.1, 0], -0.24), 8, 0.11)],
      [0.02, ring([-0.45, 0, 0], 0.2, "x", 0.9)],
      [0.02, ring([0.68, 0, 0], 0.2, "x", 0.9)],
    ])(n);
  },
};
