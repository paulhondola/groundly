/** Scene one: the switchboard. Four ways in reach the modules and the services through one core. */
import { clamp, ease, mix } from "#lib/maths.ts";
import type { Scene } from "#lib/scene.ts";

import {
  DIAMOND,
  ROUND,
  SQUARE,
  TAU,
  TRIANGLE,
  during,
  pen,
  plus,
  since,
  type Point,
} from "./pen.ts";

const MODULES = [
  "subjects",
  "indexing",
  "retrieval",
  "jobs",
  "grounding",
  "runs",
  "practice",
  "sharing",
  "system",
];

export const board: Scene = {
  still: 0.74,
  beats: [
    [
      0,
      "There are four ways in: the page, the terminal, an agent and, once it’s built, a paired phone.",
    ],
    [
      0.12,
      "They speak differently, but at the door each request becomes the same kind of message.",
    ],
    [0.23, "Every message takes one path, where it’s checked and traced."],
    [
      0.33,
      "Then it reaches the module that owns the job. Each has its own rules and guards its own data.",
    ],
    [
      0.44,
      "Core never loads a model itself. It wakes the service that can answer, only when it’s needed.",
    ],
    [0.57, "When a service has nothing to do, it stops and gives its memory back."],
    [0.66, "A new service plugs in the same way. The callers and the path stay as they are."],
    [0.78, "An agent run takes that path too, to the bridge and the sandbox."],
    [0.9, "That run is worth a closer look."],
  ],
  draw(view) {
    const { c, W, H, small, t } = view;
    const { fadeTo, dot, word, box, part, along, wire, mail, place } = pen(view);
    const rows = [0.14, 0.38, 0.62, 0.86];
    const callers = rows.map((v) => place(0.09, v));
    const doors = rows.map((v) => place(small ? 0.275 : 0.27, mix(0.46, v, small ? 0.8 : 0.72)));
    const hub = place(small ? 0.42 : 0.42, small ? 0.5 : 0.46);
    const modules = MODULES.map((_, i) =>
      place(small ? 0.56 : 0.575, small ? 0.14 + i * 0.09 : 0.14 + i * 0.08),
    );
    const bw = small ? W * 0.108 : W * 0.076;
    const sw = small ? W * 0.11 : W * 0.1;
    const bh = small ? 24 : Math.min(29, H * 0.075);
    const stateY = bh + (small ? 19 : Math.min(19, H * 0.05)); // where a service's state is written
    const serviceY = Math.min(0.89, 1 - (stateY + 3) / H);
    const services = rows.map((v) => place(small ? serviceY : 0.88, v));

    /* The last beat moves in on the bridge and the sandbox. */
    const zoom = ease((t - 0.91) / 0.09);
    const target: Point = [
      (services[1][0] + services[2][0]) / 2,
      (services[1][1] + services[2][1]) / 2,
    ];
    c.translate(mix(0, W / 2 - target[0] * 2.4, zoom), mix(0, H / 2 - target[1] * 2.4, zoom));
    c.scale(mix(1, 2.4, zoom), mix(1, 2.4, zoom));
    fadeTo(1 - ease((t - 0.955) / 0.045));

    const core = place(small ? 0.43 : 0.43, small ? 0.5 : 0.46);
    const cw = small ? W * 0.47 : W * 0.2;
    const ch = small ? H * 0.2 : H * 0.42;
    box(core, cw, ch, 0.55, 0.5);
    if (small) word("Core, on FastAPI", core[0] - cw + 2, core[1] - ch - 7, 13, 0.9, 600, "left");
    else {
      word("Core", core[0], core[1] - ch + 26, 18, 1, 600);
      word("FastAPI", core[0], core[1] - ch + 46, 13.5, 0.7, 450);
    }

    const callerNames: [string, string][] = small
      ? [
          ["Page", "SvelteKit"],
          ["Terminal", "Typer"],
          ["Agent", "MCP"],
          ["Phone", "Planned"],
        ]
      : [
          ["Page", "SvelteKit"],
          ["Terminal", "Typer"],
          ["Agent", "MCP, FastMCP"],
          ["Phone", W < 840 ? "Planned" : "Tailscale, planned"],
        ];
    callers.forEach((p, i) => {
      const a = since(t, 0.005 + i * 0.018);
      part(p, bw, bh, ...callerNames[i], a);
      wire(small ? [p[0], p[1] + bh + 4] : [p[0] + bw + 6, p[1]], doors[i], 0.3);
      wire(doors[i], hub, 0.3);
      dot(...doors[i], small ? 5 : 6, 0.85);
    });

    const R = small ? 27 : 36;
    for (let i = 0; i < 46; i++) {
      const g = (i / 46) * TAU + t * 5;
      dot(hub[0] + R * Math.cos(g), hub[1] + R * Math.sin(g), 1.7, 0.9);
    }
    const traced = since(t, 0.24);
    if (small) word("Mediary", hub[0], hub[1] + 4, 11.5, 0.85);
    else {
      word("One path", hub[0], hub[1] + R + 24, 15, 0.9, 600);
      word("Mediary", hub[0], hub[1] + R + 42, 13.5, 0.7, 450);
      word("OpenTelemetry", hub[0], hub[1] + R + 60, 13.5, 0.7 * traced, 450);
    }

    const busy = (i: number) =>
      during(t, 0.34, 0.43) * Number(i === 0 || i === 6) +
      during(t, 0.45, 0.56) * Number(i === 2) +
      during(t, 0.71, 0.77) * Number(i === 8) +
      during(t, 0.8, 0.95) * Number(i === 5);
    const mr = small ? 5.5 : Math.min(7, (H * 0.08 - 13) / 2); // leaves room for a name between two dots
    modules.forEach((p, i) => {
      wire(hub, p, 0.16);
      dot(...p, mr, 0.5 + 0.5 * busy(i));
      /* The wires meet a dot from the sides, or from above and below on phones. */
      if (!small) word(MODULES[i], p[0], p[1] - mr - 4, 12.5, busy(i), 600);
      else if (i < 8) word(MODULES[i], p[0] + 6, p[1] + 16, 12.5, busy(i), 600, "left");
      else word(MODULES[i], p[0] - 6, p[1] + 16, 12.5, busy(i), 600, "right");
    });
    const data = place(0.43, 0.945);
    const guarded = 0.6 + 0.4 * during(t, 0.33, 0.44);
    if (small)
      word("Nine modules, with data in SQLite", core[0], core[1] + ch + 15, 12, guarded, 500);
    else {
      word(
        "Nine modules, wired by Dishka",
        Math.min(modules[8][0] - W * 0.03, core[0] + cw - 98), // inside the core
        core[1] + ch - 12,
        13.5,
        0.72,
        450,
      );
      box(data, W * 0.2, Math.min(19, H * 0.05), guarded, during(t, 0.33, 0.44) * 2);
      word("One owner for each SQLite database", data[0], data[1] + 5, 14, guarded, 500);
    }

    const awake = [
      during(t, 0.475, 0.6),
      during(t, 0.82, 2),
      during(t, 0.855, 2),
      during(t, 0.72, 0.8),
    ];
    const here = [1, 1, 1, since(t, 0.665, 0.04)];
    const owner = [2, 5, 5, 8];
    const names: [string, string][] = small
      ? [
          ["Search", "BGE-M3"],
          ["Bridge", "ACP"],
          ["Sandbox", "Seatbelt"],
          ["Memory", "Planned"],
        ]
      : [
          ["Search and models", "BGE-M3, Docling, MLX"],
          ["Agent bridge", "Agent Client Protocol"],
          ["Sandbox", "Seatbelt, bubblewrap"],
          ["Memory", "MeMo, planned"],
        ];
    const serviceIn = (i: number): Point =>
      small ? [services[i][0], services[i][1] - bh - 5] : [services[i][0] - sw - 7, services[i][1]];
    services.forEach((p, i) => {
      const away = (1 - here[i]) * (small ? 20 : Math.min(90, W * 0.12 - 52));
      const at = plus(p, small ? [0, away] : [away, 0]);
      part(at, sw, bh, ...names[i], here[i], awake[i] * 2.2, 0.42 + 0.58 * awake[i]);
      if (i !== 2)
        wire(
          modules[owner[i]],
          plus(serviceIn(i), small ? [0, away] : [away, 0]),
          0.3 * here[i],
          i === 3 ? since(t, 0.695, 0.03) : 1,
        );
      const state = awake[i] > 0.5 ? "Awake" : "Asleep";
      if (!small || awake[i] > 0.5)
        word(
          state,
          at[0],
          at[1] + stateY,
          small ? 12 : 13.5,
          here[i] * (awake[i] > 0.5 ? 0.9 : 0.6),
          500,
        );
    });
    const toSandbox: [Point, Point] = small
      ? [
          [services[1][0] + sw + 1, services[1][1]],
          [services[2][0] - sw - 1, services[2][1]],
        ]
      : [
          [services[1][0], services[1][1] + bh + 28],
          [services[2][0], services[2][1] - bh - 5],
        ];
    wire(...toSandbox, 0.35);

    /* One request: caller, door, path, module and perhaps a service. */
    const send = (
      from: number,
      start: number,
      module: number,
      service: number | null = null,
      shape = from,
    ) => {
      const p = callers[from];
      const legs: [Point, Point][] = [
        [small ? [p[0], p[1] + bh + 4] : [p[0] + bw + 6, p[1]], doors[from]],
        [doors[from], hub],
        [hub, modules[module]],
      ];
      if (service !== null) legs.push([modules[module], serviceIn(service)]);
      const n = (t - start) / 0.028;
      if (n < 0 || n > legs.length + 0.4) return;
      const leg = Math.min(legs.length - 1, Math.floor(n));
      mail(
        along(...legs[leg], clamp(n - leg)),
        leg ? ROUND : shape,
        1 - clamp((n - legs.length) / 0.4),
        small ? 0.8 : 1,
      );
    };
    [0, 6, 2, 1].forEach((module, from) =>
      send(from, 0.135 + from * 0.02, module, null, [ROUND, SQUARE, TRIANGLE, DIAMOND][from]),
    );
    send(1, 0.245, 0, null, SQUARE);
    send(2, 0.275, 6, null, TRIANGLE);
    send(3, 0.33, 6, null, DIAMOND);
    send(0, 0.355, 0);
    send(2, 0.4, 2, 0, TRIANGLE);
    send(0, 0.455, 2, 0);
    send(3, 0.49, 2, 0, DIAMOND);
    send(2, 0.665, 8, 3, TRIANGLE);
    send(1, 0.7, 8, 3, SQUARE);
    send(0, 0.755, 5, 1);
    const hop = (t - 0.845) / 0.025;
    if (hop > 0 && hop < 1) mail(along(...toSandbox, hop), ROUND, 1, small ? 0.8 : 1);
  },
};
