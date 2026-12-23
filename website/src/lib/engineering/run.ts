/** Scene two: one sealed agent run, from the button to the destroyed key. */
import { ease, mix } from "#lib/maths.ts";
import type { Scene } from "#lib/scene.ts";

import { DIAMOND, ROUND, TAU, during, pen, plus, since, type Point } from "./pen.ts";

export const run: Scene = {
  still: 0.7,
  beats: [
    [0, "A student presses “Create topic map”."],
    [0.07, "Core queues the job and cuts a key for this run only: one course, one chore."],
    [0.17, "The key goes to the bridge. The agent never gets it."],
    [0.26, "The bridge asks the sandbox to start the student’s own agent, sealed in."],
    [0.36, "Over ACP, the bridge gives it the job."],
    [
      0.43,
      "It can reach its own AI model online, but the home folder, other files and Groundly’s address are closed.",
    ],
    [0.55, "To read the course, it asks over MCP through one door. The bridge adds the key."],
    [0.67, "Core checks the key, the course and the tool on every single message."],
    [0.75, "If the agent ever asks for another course, the run ends there."],
    [0.84, "Otherwise it sends its map, which is saved only if every topic has evidence."],
    [0.91, "Then the key is destroyed, and the run’s folder is deleted."],
  ],
  draw(view) {
    const { c, W, H, small, t } = view;
    const { alpha, dot, word, box, part, along, wire, mail, key, burst, place } = pen(view);
    const page = place(small ? 0.07 : 0.08, 0.5);
    const core = place(small ? 0.26 : 0.3, 0.5);
    const bridge = place(small ? 0.46 : 0.53, 0.5);
    const bw = small ? 66 : W * 0.07;
    const cw = small ? 80 : W * 0.084;
    const [ph, chh, brh] = small
      ? [Math.min(23, H * 0.065), Math.min(27, H * 0.068), Math.min(27, H * 0.068)]
      : [32, 58, 54];
    const R = small ? Math.min(W * 0.27, H * 0.135) : Math.min(W * 0.138, H * 0.36, H * 0.5 - 48);
    /* The sandbox's name goes below the dome, so both keep clear of the canvas's edge. */
    const dome = place(small ? Math.min(0.785, 1 - (R + 46) / H) : 0.84, 0.5);
    /* Two lanes between the parts: orders go out on one, requests come back on the other. */
    const out: Point = small ? [14, 0] : [0, -13];
    const back: Point = small ? [-14, 0] : [0, 13];
    const edge = (p: Point, side: number, w: number, h: number): Point =>
      small ? [p[0], p[1] + side * (h + 6)] : [p[0] + side * (w + 7), p[1]];
    const pageOut = edge(page, 1, bw, ph);
    const coreIn = edge(core, -1, cw, chh);
    const coreOut = edge(core, 1, cw, chh);
    const bridgeIn = edge(bridge, -1, bw, brh);
    const bridgeOut = edge(bridge, 1, bw, brh);

    const press = during(t, 0.015, 0.05, 0.012);
    const hired = since(t, 0.17);
    part(
      page,
      bw * (1 - 0.05 * press),
      ph * (1 - 0.08 * press),
      "Page",
      "SvelteKit",
      1,
      1 + 1.5 * press,
    );
    part(core, cw, chh, "Core", "FastAPI", 1, 1.2);
    part(
      bridge,
      bw,
      brh,
      "Bridge",
      small ? "ACP" : "ACP client",
      1,
      1.4 * hired,
      0.35 + 0.65 * hired,
    );
    wire(pageOut, coreIn, 0.35);
    [out, back].forEach((lane) => wire(plus(coreOut, lane), plus(bridgeIn, lane), 0.3));

    const sealed = since(t, 0.265, 0.06) * (1 - since(t, 0.955));
    const door: Point = small ? [dome[0], dome[1] - R] : [dome[0] - R, dome[1]];
    for (let i = 0; i < 160 && i / 160 < sealed; i++) {
      const g = (i / 160) * TAU;
      const atDoor = (small ? Math.sin(g) : Math.cos(g)) < -0.955;
      if (!atDoor) dot(dome[0] + R * Math.cos(g), dome[1] + R * Math.sin(g), 1.7, 0.95);
    }
    for (let ring = 1; ring < 4; ring++)
      for (let i = 0; i < 70; i++) {
        const g = (i / 70) * TAU;
        dot(
          dome[0] + R * Math.cos(g) * Math.cos(ring * 0.42),
          dome[1] + R * Math.sin(g),
          0.9,
          0.2 * sealed,
        );
      }
    word("Sandbox", dome[0], dome[1] + R + 24, small ? 14 : 16, sealed, 600);
    word(
      small ? "Seatbelt, bubblewrap" : "Seatbelt on macOS, bubblewrap on Linux",
      small ? dome[0] : Math.min(dome[0], W - 132),
      dome[1] + R + (small ? 41 : 44),
      small ? 11.5 : 13.5,
      0.7 * sealed,
      450,
    );

    const alive = since(t, 0.31) * (1 - since(t, 0.94, 0.02));
    const [aw, ah] = [R * 0.44, R * 0.32];
    box(dome, aw, ah, alive, 1.4);
    if (alive > 0.02) {
      alpha(alive);
      c.lineWidth = 2.6;
      c.beginPath();
      c.moveTo(dome[0] - aw * 0.55, dome[1] - ah * 0.35);
      c.lineTo(dome[0] - aw * 0.25, dome[1]);
      c.lineTo(dome[0] - aw * 0.55, dome[1] + ah * 0.35);
      c.moveTo(dome[0] - aw * 0.05, dome[1] + ah * 0.38);
      c.lineTo(dome[0] + aw * 0.4, dome[1] + ah * 0.38);
      c.stroke();
    }
    word("Agent", dome[0], dome[1] + ah + 20, 14, alive, 600);
    const agentDoor: Point = small ? [dome[0], dome[1] - ah - 6] : [dome[0] - aw - 6, dome[1]];
    const orders = since(t, 0.355) * alive;
    const requests = since(t, 0.55) * alive;
    wire(plus(bridgeOut, out), plus(agentDoor, out), 0.5 * orders);
    wire(plus(bridgeOut, back), plus(agentDoor, back), 0.5 * requests);
    const lane: Point = [(bridgeOut[0] + door[0]) / 2, (bridgeOut[1] + door[1]) / 2];
    word("ACP", ...plus(lane, small ? [44, 5] : [0, -26]), 14, orders);
    word("MCP", ...plus(lane, small ? [-44, 5] : [0, 36]), 14, requests);

    /* What the walls stop, and the one thing they let through. */
    const testing = during(t, 0.43, 0.555);
    const refused: [x: number, y: number, name: string][] = small
      ? [
          [-Math.max(68, R * 1.02), R * 0.9, "Home folder"],
          [Math.max(68, R * 1.02), R * 0.9, "Other files"],
        ]
      : [
          [-R * 0.3, -R * 1.2, "Home folder"],
          [-R * 1.05, R * 0.98, "Other files"],
        ];
    refused.forEach(([x, y, name], i) => {
      word(name, dome[0] + x, dome[1] + y + 5, small ? 13 : 15, 0.9 * testing);
      if (testing < 0.1) return;
      const g = Math.atan2(y, x);
      const u = Math.abs((((t - 0.43) * 40 + i * 0.6) % 2) - 1);
      const r = mix(R * 0.96, R * 0.55, u);
      mail([dome[0] + r * Math.cos(g), dome[1] + r * Math.sin(g)], ROUND, testing, 0.55);
      const wall = Math.max(0, 1 - u * 5);
      for (let k = -3; k < 4; k++)
        dot(
          dome[0] + R * Math.cos(g + k * 0.07),
          dome[1] + R * Math.sin(g + k * 0.07),
          2.8,
          wall * testing,
        );
    });
    const online: Point = small
      ? [Math.min(W - 42, dome[0] + Math.max(98, R + 40)), dome[1] - R * 0.6]
      : [Math.min(W - 48, dome[0] + R * 0.95), dome[1] - R * 1.12];
    const leaving: Point = [dome[0] + aw * 0.8, dome[1] - ah];
    wire(leaving, online, 0.5 * testing);
    word(small ? "Its model" : "Its AI model", online[0], online[1] - 11, small ? 13 : 15, testing);
    if (testing > 0.1) mail(along(leaving, online, (t * 26) % 1), ROUND, testing, 0.55);

    const holds = (p: Point, w: number, h: number) => plus(p, small ? [w + 24, 0] : [0, h - 16]);
    const move = ease((t - 0.17) / 0.05);
    const from = holds(core, cw, chh);
    const to = holds(bridge, bw, brh);
    key(
      [mix(from[0], to[0], move), mix(from[1], to[1], move)],
      since(t, 0.085) * (1 - since(t, 0.915, 0.02)),
      1,
    );
    burst(to, (t - 0.915) / 0.04, 32);

    const travel = (
      p: Point,
      q: Point,
      start: number,
      length: number,
      withKey?: boolean,
      shape = ROUND,
    ) => {
      const u = (t - start) / length;
      if (u < 0 || u > 1) return;
      const at = along(p, q, u);
      mail(at, shape, 1, 0.85);
      if (withKey) key(plus(at, small ? [-24, 0] : [2, 19]), 1, 0.7);
    };
    const toBridge: [Point, Point] = [plus(agentDoor, back), plus(bridgeOut, back)];
    const toCore: [Point, Point] = [plus(bridgeIn, back), plus(coreOut, back)];
    const toPage: [Point, Point] = [coreIn, pageOut];
    travel(pageOut, coreIn, 0.045, 0.03);
    travel(plus(coreOut, out), plus(bridgeIn, out), 0.175, 0.03);
    travel(plus(bridgeOut, out), plus(agentDoor, out), 0.37, 0.045);
    [0.565, 0.625].forEach((start) => {
      travel(...toBridge, start, 0.035);
      travel(...toCore, start + 0.04, 0.03, true);
    });
    [0.68, 0.705, 0.73].forEach((start) => travel(...toCore, start, 0.03, true));
    travel(...toCore, 0.765, 0.03, true, DIAMOND);
    burst(toCore[1], (t - 0.795) / 0.035, 36);
    travel(...toBridge, 0.845, 0.022);
    travel(...toCore, 0.868, 0.02, true);
    travel(...toPage, 0.895, 0.025);

    const above = Math.min(15, (core[1] - chh - page[1] - ph - 9) / 2); // midway to the page
    const noteAt: Point = small ? [core[0], core[1] - chh - above] : [core[0], core[1] + chh + 32];
    const size = small ? 13 : 15;
    const checking = during(t, 0.68, 0.752);
    ["Key", "Course", "Tool"].forEach((name, i) =>
      word(
        "✓ " + name,
        noteAt[0] + (i - 1) * (small ? 72 : 78),
        noteAt[1],
        size,
        since(t, 0.69 + i * 0.016, 0.01) * checking,
      ),
    );
    word("✕ Refused, the run ends", ...noteAt, size, during(t, 0.795, 0.835));
    word("✓ Map saved", ...noteAt, size, during(t, 0.888, 2));
  },
};
