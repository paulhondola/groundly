/* Groundly dot swarm: every object the dots can become, and the renderer that morphs between them.
   Usage: const s = new Swarm(canvas, {object: 'orb'}); s.show('connect-plug', 'terminal') */
(() => {
const {sin, cos, abs, sqrt, floor, min, max, sign, PI} = Math, TAU = 2 * PI
let seed = 1
const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647
const spread = v => (rnd() - .5) * v
const pick = a => a[floor(rnd() * a.length)]
const mix = (a, b, f) => a.map((v, k) => v + (b[k] - v) * f)

/* A point is [x, y, z, brightness, size]. A moving point is {path, u, speed, off, b, size}. */
const LIGHT = [-.45, .62, .64]
const lit = (n, low = .1) => max(low, .16 + .92 * (n[0] * LIGHT[0] + n[1] * LIGHT[1] + n[2] * LIGHT[2]))
const dir = (i, n) => { const y = 1 - 2 * (i + .5) / n, a = i * 2.39996323, r = sqrt(max(0, 1 - y * y)); return [r * cos(a), y, r * sin(a)] }
const ball = (c, r) => (i, n) => { const d = dir(i, n); return [c[0] + r * d[0], c[1] + r * d[1], c[2] + r * d[2], lit(d) * (d[2] < -.3 ? .55 : 1)] }
const line = (a, b, l = .9, w = .012, s = 1) => () => { const p = mix(a, b, rnd()); return [p[0] + spread(w), p[1] + spread(w), p[2] + spread(w), l, s] }
const ring = (c, r, axis, l = .95, w = .014) => () => { const a = rnd() * TAU, u = r * cos(a) + spread(w), v = r * sin(a) + spread(w); return axis === 'x' ? [c[0] + spread(w), c[1] + u, c[2] + v, l] : axis === 'y' ? [c[0] + u, c[1] + spread(w), c[2] + v, l] : [c[0] + u, c[1] + v, c[2] + spread(w), l] }
const loop = (pts, l, w, s) => { const f = pts.map((p, k) => line(p, pts[(k + 1) % pts.length], l, w, s)); return (i, n) => f[i % f.length](i, n) }
/* Fill n points from weighted parts; the last part takes the remainder. */
const fill = parts => n => { const total = parts.reduce((s, p) => s + p[0], 0), out = []; parts.forEach(([w, f], k) => { const m = k === parts.length - 1 ? n - out.length : floor(n * w / total); for (let i = 0; i < m; i++) out.push(f(i, m)) }); return out }

/* Streams. Passages travel as small sheets of dots, questions as small round clusters. */
const sheets = (path, count, speed) => i => { const k = i % count, r = floor(i / count) % 20; return {path, u: k / count, speed, off: [((r % 5) - 2) * .024, (floor(r / 5) - 1.5) * .034, 0], b: r < 5 ? 1 : .72, size: 1} }
const beads = (path, count, speed) => i => { const k = i % count, d = dir(floor(i / count) % 18, 18); return {path, u: k / count, speed, off: d.map(v => v * .042), b: .55 + .45 * max(0, d[1]), size: 1} }
const sheet = j => [((j % 5) - 2) * .024, (floor(j / 5) % 4 - 1.5) * .034, .03]
const bead = j => dir(j % 18, 18).map(v => v * .045)
const soft = f => { f = max(0, min(1, f)); return f * f * (3 - 2 * f) }
const barrel = c => i => { const a = rnd() * TAU, x = rnd(), e = i % 4 === 0, N = [0, cos(a), sin(a)], r = .2 - .05 * x * x; return [c[0] + (e ? pick([0, .1, .2, .32]) : .32 * x), c[1] + r * N[1], c[2] + r * N[2], e ? .95 : lit(N) * .8] }
const arc = (a, b, h) => u => [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u + h * sin(PI * u), a[2] + (b[2] - a[2]) * u]

/* Agents: whoever the student connects. Each one is a list of parts around a centre, about r in size. */
const AGENTS = {
  orb: (c, r) => [[1, ball(c, r)]],
  terminal: (c, r) => {
    const w = r * 1.12, h = r * .82, P = (x, y, z = .06) => [c[0] + x, c[1] + y, c[2] + z * r / .4], frame = z => loop([P(-w, -h, z), P(w, -h, z), P(w, h, z), P(-w, h, z)], z > 0 ? .95 : .35)
    const back = () => [...P(spread(2 * w), spread(2 * h), .05), .13]
    const chev = [P(-w * .68, h * .3), P(-w * .3, -h * .06), P(-w * .68, -h * .42)]
    return [[.3, frame(.06)], [.1, frame(-.06)], [.09, line(P(-w, h * .64), P(w, h * .64), .6)], [.07, (i, n) => ball(P(-w * .84 + (i % 3) * r * .16, h * .82), r * .042)(floor(i / 3), n / 3)], [.17, (i, n) => line(chev[i % 2], chev[i % 2 + 1], 1, .035, 1.15)(i, n)], [.09, line(P(-w * .1, -h * .42), P(w * .34, -h * .42), 1, .035, 1.15)], [.2, back]]
  },
  helper: (c, r) => { // our own small robot: a capsule head with a visor, floating over a bell-shaped body
    const head = (i, n) => { const d = dir(i, n), q = 3.2, a = [1.02, .68, .66], k = (abs(d[0] / a[0]) ** q + abs(d[1] / a[1]) ** q + abs(d[2] / a[2]) ** q) ** (-1 / q), p = d.map(v => v * k * r); const visor = d[2] > .15 && abs(p[1]) < r * .3 && abs(p[0]) < r * .76; return [c[0] + p[0], c[1] + r * .28 + p[1], c[2] + p[2], visor ? .03 : lit(d) * (d[2] < -.2 ? .4 : 1)] }
    const rim = () => { const a = rnd() * TAU, q = .45, x = sign(cos(a)) * abs(cos(a)) ** q * r * .78, y = sign(sin(a)) * abs(sin(a)) ** q * r * .31; return [c[0] + x, c[1] + r * .28 + y, c[2] + r * .68, .8] }
    const eye = (i, n) => { const s = i % 2 ? 1 : -1, d = dir(floor(i / 2), n / 2); return [c[0] + s * r * .34 + d[0] * r * .1, c[1] + r * .28 + d[1] * r * .15, c[2] + r * .7 + d[2] * r * .05, 1, 1.1] }
    const body = (i, n) => { const v = i / n, a = i * 2.39996, w = r * (.24 + .36 * sin(v * PI * .62)), d = [cos(a), .2, sin(a)]; return [c[0] + w * d[0], c[1] - r * (.55 + .55 * v), c[2] + w * d[2], lit(d) * (d[2] < -.2 ? .4 : 1)] }
    return [[.46, head], [.1, rim], [.12, eye], [.04, line([c[0], c[1] + r * .96, c[2]], [c[0], c[1] + r * 1.2, c[2]], .8)], [.05, ball([c[0], c[1] + r * 1.28, c[2]], r * .09)], [.23, body]]
  }
}
const agent = (kind, c, r, weight) => { const parts = AGENTS[kind](c, r), t = parts.reduce((s, p) => s + p[0], 0); return parts.map(([w, f]) => [w / t * weight, f]) }

/* Objects */
const leaf = (s, u, v, l = 0) => [s * (.03 + 1.02 * u), .2 * sin(PI * u ** .72) + .05 * u - .05 * l, (v - .5) * 1.42]
const hubs = Array.from({length: 9}, (_, i) => dir(i, 9).map((v, k) => v * (k ? .86 : 1.18)))
const hook = u => { if (u < .7) { const a = (172 - 228 * u / .7) * PI / 180; return [.42 * cos(a), .42 + .42 * sin(a)] } const f = (u - .7) / .3, g = 1 - f; return [g * g * .235 + .04 * g * f, g * g * .07 - .12 * g * f - .4 * f * f] }
const tube = (at, r) => () => { const u = rnd(), a = rnd() * TAU, [x, y] = at(u), [p, q] = at(min(1, u + .01)), [m, n] = at(max(0, u - .01)), t = Math.atan2(q - n, p - m), N = [-cos(a) * sin(t), cos(a) * cos(t), sin(a)]; return [x + r * N[0], y + r * N[1], r * N[2], lit(N) * (N[2] < -.3 ? .5 : 1)] }

const OBJECTS = {
  orb: {name: 'Orb', action: 'Start', says: 'groundly start', spin: 1, pitch: .15, build: fill([[1, ball([0, 0, 0], 1)]])},
  book: {span: 1.38, name: 'Book', action: 'Index', says: 'groundly index apd ~/Courses/parallel-algorithms', pitch: .82, build: fill([
    [.62, i => { const s = i % 2 ? 1 : -1, l = floor(rnd() * 13); let u = .12 + rnd() * (l ? l % 5 === 4 ? .44 : .76 : .42); if (s < 0) u = .98 - u; return [...leaf(s, u, .1 + l * .066 + spread(l ? .012 : .024)), l ? .78 : 1] }],
    [.14, i => [...leaf(i % 2 ? 1 : -1, rnd(), rnd()), .16]],
    [.24, i => { const s = i % 2 ? 1 : -1, l = floor(rnd() * 5), e = rnd(); return [...(e < .45 ? leaf(s, rnd(), 1, l) : e < .62 ? leaf(s, rnd(), 0, l) : leaf(s, 1, rnd(), l)), .8 - .1 * l] }]])},
  rows: {span: 1.1, name: 'Ranked rows', action: 'Search', says: '“Who gets the next chunk of work?”', pitch: .1, build: fill([[1, () => { const w = [2.1, 1.62, 1.28, .92, .6], k = pick([0, 0, 0, 0, 1, 1, 1, 2, 2, 3, 3, 4]), a = rnd() * TAU, r = .105, N = [0, cos(a), sin(a)]; return [-1.05 + rnd() * w[k], .78 - k * .39 + r * N[1], r * N[2], lit(N) * (k ? .62 : 1.15)] }]])},
  'connect-bridge': {span: 1.85, name: 'Bridge', action: 'Connect an agent', says: 'claude mcp add --scope user groundly -- groundly mcp', pitch: .12, agent: 1, build: (n, who) => { const L = [-1.12, 0, 0], A = [1.2, 0, 0], r = who === 'orb' ? .44 : .5, a = [-.5, .1, 0], b = [.7, .1, 0]; return fill([[.38, ball(L, .66)], ...agent(who, A, r, .34), [.15, sheets(arc(a, b, .24), 9, .11)], [.09, beads(arc([.7, -.1, 0], [-.5, -.1, 0], -.24), 8, .11)], [.02, ring([-.45, 0, 0], .2, 'x', .9)], [.02, ring([.68, 0, 0], .2, 'x', .9)]])(n) }},
  'connect-plug': {span: 1.85, name: 'Plug', action: 'Connect an agent', says: 'claude mcp add --scope user groundly -- groundly mcp', pitch: .16, agent: 1, build: (n, who) => {
    // One cycle: the plug draws back, slides home, then passages run out along the cable and questions run back.
    const slide = u => -.24 * (u < .1 ? 1 - soft(u / .1) : u < .26 ? 0 : soft((u - .26) / .1)), moving = f => (i, m) => { const p = f(i, m); return {path: u => [slide(u), 0, 0], u: 0, speed: .07, off: p.slice(0, 3), b: p[3], size: 1} }
    const cable = (v, u) => { const x = .12 + slide(u); return [x + ((who === 'orb' ? .84 : .71) - x) * v, -.34 * sin(PI * v), 0] }, wire = () => { const v = rnd(), a = rnd() * TAU; return {path: u => cable(v, u), u: 0, speed: .07, off: [0, .024 * cos(a), .024 * sin(a)], b: .5 + .35 * cos(a), size: 1} }
    const signal = (dots, start, back) => i => { const k = i % 4, d = dots(floor(i / 4)); return {path: u => { const v = max(0, min(1, (u - start - k * .035) / .2)); return cable(back ? 1 - v : v, u) }, u: 0, speed: .07, off: d, b: 1, size: 1.15} }
    return fill([[.37, ball([-1.16, 0, 0], .66)], ...agent(who, [1.24, 0, 0], who === 'orb' ? .42 : .48, .34), [.03, ring([-.52, 0, 0], .24, 'x', 1)], [.05, moving(i => { const s = i % 2 ? .085 : -.085; return [-.42 + rnd() * .22, s + spread(.034), spread(.034), 1] })], [.14, moving(barrel([-.2, 0, 0]))], [.05, wire], [.03, signal(sheet, .4)], [.03, signal(bead, .7, 1)]])(n) }},
  map: {span: 1.4, name: 'Topic map', action: 'Map', says: '“Map the topics in apd”', spin: 1, pitch: .12, build: fill([[1, i => { const h = hubs[i % 9], k = rnd(), d = dir(floor(rnd() * 5), 5), l = h.map((v, j) => v + d[j] * .34); if (k < .34) return ball(h, .12)(floor(rnd() * 110), 110); if (k < .66) return ball(l, .048)(floor(rnd() * 30), 30); const own = k < .86; return [...mix(h, own ? l : hubs[(i + pick([1, 2])) % 9], rnd()), own ? .5 : .28] }]])},
  question: {name: 'Question mark', action: 'Test', says: '“Write questions on the schedule clause”', pitch: .05, build: fill([[.84, tube(hook, .125)], [.16, ball([0, -.82, 0], .16)]])},
  check: {name: 'Check mark', action: 'Master a topic', says: '9 of the last 10 answers correct', pitch: .06, build: fill([[.52, (i, n) => { const a = rnd() * TAU, b = rnd() * TAU, N = [cos(b) * cos(a), cos(b) * sin(a), sin(b)], r = .055; return [.92 * cos(a) + r * N[0], .92 * sin(a) + r * N[1], r * N[2], lit(N) * .75] }], [.48, tube(u => u < .36 ? [-.44 + .3 / .36 * u, -.02 - .32 / .36 * u] : [-.14 + .6 * (u - .36) / .64, -.34 + .72 * (u - .36) / .64], .095)]])},
  'sandbox-box': {span: 2.05, name: 'Box', action: 'Sandbox an agent', says: 'The agent runs sealed off, with one door to Groundly', pitch: .24, turn: -.42, agent: 1, build: (n, who) => { const C = [.72, 0, 0], h = .74, X = C[0] - h, V = (x, y, z) => [C[0] + x * h, y * h, z * h], S = [-1, 1], edges = []; S.forEach(a => S.forEach(b => edges.push([V(-1, a, b), V(1, a, b)], [V(a, -1, b), V(a, 1, b)], [V(a, b, -1), V(a, b, 1)])))
    const wall = i => { const g = 9, u = -1 + 2 * floor(rnd() * g) / (g - 1), v = -1 + 2 * floor(rnd() * g) / (g - 1), f = i % 3; return [...(f === 0 ? V(1, u, v) : f === 1 ? V(u, -1, v) : V(u, v, -1)), .2] }
    const door = loop([[X, -.24, -.2], [X, -.24, .2], [X, .24, .2], [X, .24, -.2]], 1, .02, 1.2), stray = i => { const d = dir(i % 14, 14), to = V(...d.map(v => max(-1, min(1, v * 1.5)))); return {path: u => mix(C, to, .45 + .52 * abs(1 - 2 * u)), u: (i % 14) / 14, speed: .16, off: [spread(.03), spread(.03), spread(.03)], b: .5, size: .9} }
    return fill([[.2, ball([-1.5, 0, 0], .46)], ...agent(who, C, .36, .27), [.24, (i, m) => line(...edges[i % 12], .92, .012)(i, m)], [.08, wall], [.05, door], [.09, sheets(arc([-1.06, .07, 0], [.34, .07, 0], .03), 9, .1)], [.05, beads(arc([.34, -.1, 0], [-1.06, -.1, 0], -.03), 8, .1)], [.02, stray]])(n) }},
  'sandbox-dome': {span: 2.05, name: 'Dome', action: 'Sandbox an agent', says: 'The agent runs sealed off, with one door to Groundly', pitch: .22, turn: -.42, agent: 1, build: (n, who) => { const C = [.72, -.14, 0], R = .86, y0 = -.62, X = C[0] - R, H = 1.32
    const shell = i => { const a = rnd() * TAU, v = i % 5 < 2 ? pick([.2, .4, .6, .8]) : rnd(), w = cos(v * PI / 2), d = [w * cos(a), sin(v * PI / 2), w * sin(a)], rib = i % 5 < 2; return [C[0] + R * d[0], y0 + H * d[1], R * d[2], (rib ? .42 : .14) + .75 * max(0, lit(d, 0) - .55)] }
    const door = i => { const u = rnd() * 2.6; const [z, y] = u < .8 ? [-.2, y0 + .4 * u / .8] : u > 1.8 ? [.2, y0 + .4 * (u - 1.8) / .8] : [-.2 * cos((u - .8) * PI), y0 + .4 + .2 * sin((u - .8) * PI)]; return [X + .03 + spread(.02), y + spread(.02), z, 1, 1.2] }
    const cable = arc([-.7, -.2, 0], [.36, -.2, 0], -.2), wire = tube(u => cable(u), .022) // the same plug, its cable running in through the door
    return fill([[.2, ball([-1.5, -.2, 0], .46)], ...agent(who, C, .34, .27), [.24, shell], [.09, ring([C[0], y0, 0], R, 'y', .9)], [.05, ring([C[0], y0 - .06, 0], R + .05, 'y', .5)], [.05, door], [.06, barrel([-1.03, -.2, 0])], [.04, wire], [.03, sheets(cable, 3, .1)], [.02, beads(u => cable(1 - u), 3, .1)]])(n) }},
  // The server box holds Core and its seven modules. The model box holds the reader, the embedder and the reranker.
  boxes: {span: 1.95, name: 'Joined boxes', action: 'Architecture', says: 'One server, one model process, one private link', pitch: .24, turn: .3, build: n => {
    const A = [-1.08, 0, 0], B = [1.08, 0, 0], h = .62, S = [-1, 1], frame = C => { const V = (x, y, z) => [C[0] + x * h, y * h, z * h], e = []; S.forEach(a => S.forEach(b => e.push([V(-1, a, b), V(1, a, b)], [V(a, -1, b), V(a, 1, b)], [V(a, b, -1), V(a, b, 1)]))); return (i, m) => line(...e[i % 12], .92, .012)(i, m) }
    const seven = (i, m) => { const a = (i % 7) / 7 * TAU + .3; return ball([A[0] + .42 * cos(a), .42 * sin(a), 0], .075)(floor(i / 7), Math.ceil(m / 7)) }, link = arc([A[0] + h, 0, 0], [B[0] - h, 0, 0], 0)
    return fill([[.2, frame(A)], [.2, frame(B)], [.13, ball(A, .23)], [.13, seven], [.09, ball([B[0], .24, .1], .2)], [.09, ball([B[0] - .26, -.2, 0], .2)], [.09, ball([B[0] + .26, -.2, 0], .2)], [.03, tube(link, .02)], [.015, ring([A[0] + h, 0, 0], .12, 'x', 1)], [.015, ring([B[0] - h, 0, 0], .12, 'x', 1)], [.03, sheets(link, 3, .14)], [.02, beads(u => link(1 - u), 3, .14)]])(n) }}
}

const DOT = '#e7eaee'
class Swarm {
  constructor(canvas, {object = 'orb', agent = 'orb', count = 2600, frame = () => ({x: .5, y: .5, w: .44, h: .37}), still = matchMedia('(prefers-reduced-motion: reduce)').matches} = {}) {
    Object.assign(this, {canvas, ctx: canvas.getContext('2d'), count, frame, still, t: 2, p: 1, last: 0, busy: false, seen: true, paused: still, cache: {}})
    this.delay = Array.from({length: count}, (_, i) => (i * .6180339) % 1)
    this.order = Array.from({length: count}, (_, i) => i).sort((a, b) => (a * .7548776) % 1 - (b * .7548776) % 1)
    this.dot = document.createElement('canvas'); this.dot.width = this.dot.height = 16
    const d = this.dot.getContext('2d'); d.fillStyle = DOT; d.arc(8, 8, 7, 0, TAU); d.fill()
    this.from = this.to = this.get(object, agent)
    this.sizes = new ResizeObserver(() => this.wake()); this.sizes.observe(canvas)
    this.sight = new IntersectionObserver(e => { this.seen = e[e.length - 1].isIntersecting; if (this.seen) this.wake() }); this.sight.observe(canvas)
  }
  get(id, who) { const o = OBJECTS[id], key = o.agent ? id + who : id; if (!this.cache[key]) { seed = 7; const pts = o.build(this.count, who); this.cache[key] = {o, pts: this.order.map(i => pts[i])} } return this.cache[key] }
  show(id, who = 'orb') { this.held = false; this.from = this.p < .5 ? this.from : this.to; this.to = this.get(id, who); this.p = this.still ? 1 : 0; this.wake() }
  /* Morph under someone else's control, such as scrolling. */
  scrub(a, b, p, who = 'orb') { this.from = this.get(a, who); this.to = this.get(b, who); this.p = p; this.held = true; this.wake() }
  pause(on) { this.paused = on; this.wake() }
  place({o, pts}, i) {
    let q = pts[i]
    if (q.path) { const u = ((q.u + this.t * q.speed) % 1 + 1) % 1, c = q.path(u); q = [c[0] + q.off[0], c[1] + q.off[1], c[2] + q.off[2], q.b, q.size] }
    const y = o.spin ? this.t * .12 : .2 * sin(this.t * .45) + (o.turn || 0), P = o.pitch, X = q[0] * cos(y) + q[2] * sin(y), Z = q[2] * cos(y) - q[0] * sin(y)
    return [X, q[1] * cos(P) - Z * sin(P), q[1] * sin(P) + Z * cos(P), q[3], q[4] || 1]
  }
  draw() {
    const {canvas, ctx, from, to, p} = this, W = canvas.clientWidth, H = canvas.clientHeight, dpr = min(2, devicePixelRatio || 1); if (!W) return
    if (canvas.width !== floor(W * dpr) || canvas.height !== floor(H * dpr)) { canvas.width = floor(W * dpr); canvas.height = floor(H * dpr) }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H)
    const f = this.frame(), size = ({o}) => min(H * f.h, W * f.w / (o.span || 1)), k = size(from) + (size(to) - size(from)) * p, base = max(1.25, min(2.5, k / 62)) * sqrt(2600 / this.count) ** .5
    for (let i = 0; i < this.count; i++) {
      let g = max(0, min(1, p * 1.4 - this.delay[i] * .4)); g = g * g * (3 - 2 * g)
      let q = g < 1 ? this.place(from, i) : this.place(to, i)
      if (g > 0 && g < 1) { const b = this.place(to, i), w = sin(PI * g) * .24, h = this.delay[i] * TAU + g * 3; q = mix(q, b, g); q[0] += w * cos(h); q[1] += w * sin(h) }
      const s = 1 / (1 - .2 * q[2]), d = base * s * s * q[4]
      ctx.globalAlpha = max(.02, min(1, q[3])); ctx.drawImage(this.dot, W * f.x + q[0] * k * s - d / 2, H * f.y - q[1] * k * s - d / 2, d, d)
    }
    ctx.globalAlpha = 1
  }
  wake() { if (!this.busy && this.seen) { this.busy = true; requestAnimationFrame(n => { this.busy = false; const dt = min(.05, (n - this.last) / 1000); this.last = n; if (!this.paused) this.t += dt; const morph = !this.held && this.p < 1; if (morph) this.p = min(1, this.p + dt / 1.3); this.draw(); if (!this.paused || morph) this.wake() }) } }
}
Object.assign(window, {Swarm, SWARM_OBJECTS: OBJECTS, SWARM_AGENTS: {orb: 'Orb', terminal: 'Terminal', helper: 'Helper'}})
})()
