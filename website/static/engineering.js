/* Two scroll scenes: how requests reach the core and its services, then one sealed agent run. */
{
  const TAU = Math.PI * 2;
  const since = (t, from, length = 0.03) => ease((t - from) / length);
  const during = (t, from, to, length = 0.02) =>
    since(t, from, length) * (1 - since(t, to, length));
  const plus = (p, q) => [p[0] + q[0], p[1] + q[1]];

  /* Drawing. These point at whichever canvas is being painted. */
  let c, W, H, small, fade;

  const alpha = (a) => (c.globalAlpha = clamp(a) * fade);
  function dot(x, y, r, a = 1) {
    if (a < 0.02) return;
    alpha(a);
    c.beginPath();
    c.arc(x, y, r, 0, TAU);
    c.fill();
  }
  function word(text, x, y, size = 15, a = 1, weight = 560, align = "center") {
    if (a < 0.02) return;
    alpha(a);
    c.textAlign = align;
    c.font = `${weight} ${size}px Geist, system-ui, sans-serif`;
    c.fillText(text, x, y);
  }
  function box([x, y], w, h, a = 1, light = 0) {
    if (a < 0.02) return;
    alpha(0.09 * light * a);
    c.fillRect(x - w, y - h, 2 * w, 2 * h);
    const corners = [
      [x - w, y - h],
      [x + w, y - h],
      [x + w, y + h],
      [x - w, y + h],
      [x - w, y - h],
    ];
    for (let i = 1; i < 5; i++) {
      const [p, q] = [corners[i - 1], corners[i]];
      const n = Math.round(Math.hypot(q[0] - p[0], q[1] - p[1]) / 6);
      for (let k = 0; k < n; k++) dot(mix(p[0], q[0], k / n), mix(p[1], q[1], k / n), 1.3, a);
    }
  }
  /* A named part, with the technology behind it on the second line. */
  function part(at, w, h, name, tech, a = 1, light = 0.6, dim = 1) {
    box(at, w, h, a * dim, light);
    word(name, at[0], at[1] + (tech ? -3 : 5), small ? 13 : 16, a * dim, 600);
    word(tech, at[0], at[1] + (small ? 13 : 17), small ? 11.5 : 13.5, a * dim * 0.72, 450);
  }
  const along = (p, q, u) => {
    const e = ease(u);
    return small
      ? [mix(p[0], q[0], e), mix(p[1], q[1], u)]
      : [mix(p[0], q[0], u), mix(p[1], q[1], e)];
  };
  function wire(p, q, a, upTo = 1) {
    const n = Math.max(4, Math.hypot(q[0] - p[0], q[1] - p[1]) / 9);
    for (let i = 0; i <= n && i / n <= upTo; i++) dot(...along(p, q, i / n), 1.05, a);
  }
  /* A request, in its sender's own shape until the door turns it into a plain message. */
  const [ROUND, SQUARE, TRIANGLE, DIAMOND] = [0, 1, 2, 3];
  function mail([x, y], shape = ROUND, a = 1, size = 1) {
    if (a < 0.02) return;
    alpha(a);
    const r = 7 * size;
    c.beginPath();
    if (shape === SQUARE) c.rect(x - r * 0.9, y - r * 0.9, 1.8 * r, 1.8 * r);
    else if (shape === TRIANGLE) {
      c.moveTo(x - r, y + r * 0.85);
      c.lineTo(x + r, y + r * 0.85);
      c.lineTo(x, y - r);
    } else if (shape === DIAMOND) {
      c.moveTo(x, y - r * 1.2);
      c.lineTo(x + r * 1.2, y);
      c.lineTo(x, y + r * 1.2);
      c.lineTo(x - r * 1.2, y);
    } else c.arc(x, y, r, 0, TAU);
    c.fill();
  }
  function key([x, y], a = 1, s = 1) {
    if (a < 0.02) return;
    alpha(a);
    c.lineWidth = 2.6 * s;
    c.beginPath();
    c.arc(x - 7 * s, y, 5.5 * s, 0, TAU);
    c.moveTo(x - 1.5 * s, y);
    c.lineTo(x + 13 * s, y);
    c.moveTo(x + 8 * s, y);
    c.lineTo(x + 8 * s, y + 5 * s);
    c.moveTo(x + 12.5 * s, y);
    c.lineTo(x + 12.5 * s, y + 6 * s);
    c.stroke();
  }
  function burst([x, y], u, reach) {
    if (u <= 0 || u >= 1) return;
    for (let i = 0; i < 16; i++) {
      const g = (i / 16) * TAU;
      dot(x + reach * u * Math.cos(g), y + reach * u * Math.sin(g), 2, 1 - u);
    }
  }
  /* Places are given along the flow, then across it. The flow runs down on phones. */
  const place = (flow, across) => (small ? [across * W, flow * H] : [flow * W, across * H]);

  /* Scene one: the switchboard */
  const board = {
    still: 0.72,
    beats: [
      [0, "There are four ways in: the page, the terminal, an agent and a paired phone."],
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
    draw(t) {
      const rows = [0.14, 0.38, 0.62, 0.86];
      const callers = rows.map((v) => place(0.09, v));
      const doors = rows.map((v) => place(small ? 0.275 : 0.27, mix(0.46, v, small ? 0.8 : 0.72)));
      const hub = place(small ? 0.42 : 0.42, small ? 0.5 : 0.46);
      const modules = Array.from({ length: 9 }, (_, i) =>
        place(small ? 0.56 : 0.575, small ? 0.14 + i * 0.09 : 0.14 + i * 0.08),
      );
      const services = rows.map((v) => place(small ? 0.89 : 0.88, v));
      const bw = small ? W * 0.108 : W * 0.076;
      const sw = small ? W * 0.11 : W * 0.1;
      const bh = small ? 24 : 29;

      /* The last beat moves in on the bridge and the sandbox. */
      const zoom = ease((t - 0.91) / 0.09);
      const target = [(services[1][0] + services[2][0]) / 2, (services[1][1] + services[2][1]) / 2];
      c.translate(mix(0, W / 2 - target[0] * 2.4, zoom), mix(0, H / 2 - target[1] * 2.4, zoom));
      c.scale(mix(1, 2.4, zoom), mix(1, 2.4, zoom));
      fade = 1 - ease((t - 0.955) / 0.045);

      const core = place(small ? 0.43 : 0.43, small ? 0.5 : 0.46);
      const cw = small ? W * 0.47 : W * 0.2;
      const ch = small ? H * 0.2 : H * 0.42;
      box(core, cw, ch, 0.55, 0.5);
      if (small) word("Core, on FastAPI", core[0] - cw + 2, core[1] - ch - 9, 13, 0.9, 600, "left");
      else {
        word("Core", core[0], core[1] - ch + 26, 18, 1, 600);
        word("FastAPI", core[0], core[1] - ch + 46, 13.5, 0.7, 450);
      }

      const callerNames = small
        ? [
            ["Page", "SvelteKit"],
            ["Terminal", "Typer"],
            ["Agent", "MCP"],
            ["Phone", "Tailscale"],
          ]
        : [
            ["Page", "SvelteKit"],
            ["Terminal", "Typer"],
            ["Agent", "MCP, FastMCP"],
            ["Phone", "Tailscale"],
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

      const busy = (i) =>
        during(t, 0.34, 0.43) * (i === 0 || i === 6) +
        during(t, 0.45, 0.56) * (i === 2) +
        during(t, 0.71, 0.77) * (i === 8) +
        during(t, 0.8, 0.95) * (i === 5);
      modules.forEach((p, i) => {
        wire(hub, p, 0.16);
        dot(...p, small ? 5.5 : 7, 0.5 + 0.5 * busy(i));
      });
      const data = place(0.43, 0.945);
      const guarded = 0.45 + 0.55 * during(t, 0.33, 0.44);
      if (small)
        word("Nine modules, with data in SQLite", core[0], core[1] + ch - 12, 12, guarded, 500);
      else {
        word(
          "Nine modules, wired by Dishka",
          modules[8][0] - W * 0.03,
          core[1] + ch - 12,
          13.5,
          0.72,
          450,
        );
        box(data, W * 0.2, 19, guarded, during(t, 0.33, 0.44) * 2);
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
      const names = small
        ? [
            ["Search", "BGE-M3"],
            ["Bridge", "ACP"],
            ["Sandbox", "Seatbelt"],
            ["Memory", "MeMo"],
          ]
        : [
            ["Search and models", "BGE-M3, Docling, MLX"],
            ["Agent bridge", "Agent Client Protocol"],
            ["Sandbox", "Seatbelt, bubblewrap"],
            ["Memory", "MeMo"],
          ];
      const serviceIn = (i) =>
        small
          ? [services[i][0], services[i][1] - bh - 5]
          : [services[i][0] - sw - 7, services[i][1]];
      services.forEach((p, i) => {
        const away = (1 - here[i]) * (small ? 60 : 90);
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
            at[1] + bh + 19,
            small ? 12 : 13.5,
            here[i] * (awake[i] > 0.5 ? 0.9 : 0.45),
            500,
          );
      });
      const toSandbox = small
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
      const send = (from, start, module, service = null, shape = from) => {
        const p = callers[from];
        const legs = [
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

  /* Scene two: the sealed run */
  const run = {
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
    draw(t) {
      const page = place(small ? 0.07 : 0.08, 0.5);
      const core = place(small ? 0.26 : 0.3, 0.5);
      const bridge = place(small ? 0.46 : 0.53, 0.5);
      const dome = place(small ? 0.785 : 0.84, 0.5);
      const bw = small ? 66 : W * 0.07;
      const cw = small ? 80 : W * 0.084;
      const [ph, chh, brh] = small ? [23, 27, 27] : [32, 58, 54];
      const R = small ? Math.min(W * 0.27, H * 0.135) : Math.min(W * 0.138, H * 0.36);
      /* Two lanes between the parts: orders go out on one, requests come back on the other. */
      const out = small ? [14, 0] : [0, -13];
      const back = small ? [-14, 0] : [0, 13];
      const edge = (p, side, w, h) =>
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
        1 + 2 * press,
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
      const door = small ? [dome[0], dome[1] - R] : [dome[0] - R, dome[1]];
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
        dome[0],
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
      const agentDoor = small ? [dome[0], dome[1] - ah - 6] : [dome[0] - aw - 6, dome[1]];
      const orders = since(t, 0.355) * alive;
      const requests = since(t, 0.55) * alive;
      wire(plus(bridgeOut, out), plus(agentDoor, out), 0.5 * orders);
      wire(plus(bridgeOut, back), plus(agentDoor, back), 0.5 * requests);
      const lane = [(bridgeOut[0] + door[0]) / 2, (bridgeOut[1] + door[1]) / 2];
      word("ACP", ...plus(lane, small ? [44, 5] : [0, -26]), 14, orders);
      word("MCP", ...plus(lane, small ? [-44, 5] : [0, 36]), 14, requests);

      /* What the walls stop, and the one thing they let through. */
      const testing = during(t, 0.43, 0.555);
      const refused = small
        ? [
            [-R * 1.02, R * 0.9, "Home folder"],
            [R * 1.02, R * 0.9, "Other files"],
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
      const online = small
        ? [Math.min(W - 42, dome[0] + R + 40), dome[1] - R * 0.6]
        : [Math.min(W - 48, dome[0] + R * 0.95), dome[1] - R * 1.12];
      const leaving = [dome[0] + aw * 0.8, dome[1] - ah];
      wire(leaving, online, 0.5 * testing);
      word(
        small ? "Its model" : "Its AI model",
        online[0],
        online[1] - 11,
        small ? 13 : 15,
        testing,
      );
      if (testing > 0.1) mail(along(leaving, online, (t * 26) % 1), ROUND, testing, 0.55);

      const holds = (p, w, h) => plus(p, small ? [w + 24, 0] : [0, h - 16]);
      const move = ease((t - 0.17) / 0.05);
      const from = holds(core, cw, chh);
      const to = holds(bridge, bw, brh);
      key(
        [mix(from[0], to[0], move), mix(from[1], to[1], move)],
        since(t, 0.085) * (1 - since(t, 0.915, 0.02)),
        1,
      );
      burst(to, (t - 0.915) / 0.04, 32);

      const travel = (p, q, start, length, withKey, shape = ROUND) => {
        const u = (t - start) / length;
        if (u < 0 || u > 1) return;
        const at = along(p, q, u);
        mail(at, shape, 1, 0.85);
        if (withKey) key(plus(at, small ? [-24, 0] : [2, 19]), 1, 0.7);
      };
      const toBridge = [plus(agentDoor, back), plus(bridgeOut, back)];
      const toCore = [plus(bridgeIn, back), plus(coreOut, back)];
      const toPage = [coreIn, pageOut];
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

      const noteAt = small ? [core[0], core[1] - chh - 15] : [core[0], core[1] + chh + 32];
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

  for (const [id, scene] of Object.entries({ board, run }))
    pinnedScene(document.getElementById(id), {
      beats: scene.beats,
      still: scene.still,
      draw(view) {
        ({ c, W, H, small } = view);
        fade = 1;
        c.lineCap = c.lineJoin = "round";
        scene.draw(view.t);
      },
    });
}
