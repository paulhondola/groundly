/* Measured results. Every number here comes from a record linked on the page. */
{
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const MUTE = "#a6aeba";
  const INK = "#e7eaee";
  const QUERIES = 50;

  /* Phase 3 bench record, then the phase 5a median of three trials. */
  const VERSIONS = [
    { name: "Meaning (dense) alone", mrr: 0.771, hits: 49, time: "38 ms" },
    { name: "+ Weighted terms (sparse)", mrr: 0.69, hits: 46, time: "84 ms" },
    { name: "+ Keywords (BM25)", mrr: 0.707, hits: 46, time: "28 ms" },
    { name: "+ reranker", mrr: 0.835, hits: 47, time: "624 ms" },
    { name: "+ split by structure", mrr: 0.84, hits: 48, time: "579 ms", note: "Groundly today" },
  ];
  const [LOW, HIGH] = [0.6, 0.9]; // the ends of the MRR scale
  const row = ({ name, mrr, hits, time, note }) =>
    `<div class="st ${note ? "k" : ""}"><span>${name}${note ? `<small>${note}</small>` : ""}</span>` +
    `<span class="hits" data-l="Top 8"><span aria-hidden="true">${"<i></i>".repeat(hits)}${'<i class="o"></i>'.repeat(QUERIES - hits)}</span><b>${hits} of ${QUERIES}</b></span>` +
    `<span class="mrr" data-l="MRR"><span aria-hidden="true"><i style="left:${((mrr - LOW) / (HIGH - LOW)) * 100}%"></i></span><b>${mrr.toFixed(3)}</b></span>` +
    `<span data-l="Median search">${time}</span></div>`;
  $("#steps").innerHTML =
    '<div class="st h"><span>Version</span><span>Exact page in the top 8</span><span>MRR</span><span>Median search</span></div>' +
    VERSIONS.map(row).join("") +
    '<div class="st axis" aria-hidden="true"><span></span><span></span><span class="mrr"><span><em style="left:0">0.6</em><em style="left:50%">0.75</em><em style="left:100%">0.9</em></span></span><span></span></div>';

  /* Splitting by structure against the splitter before it: [query, place before, place after].
     These are the 13 queries that moved in the phase 5a record. null means not in the top 8. */
  const BETTER = [
    [32, 3, 1],
    [13, 2, 1],
    [35, 2, 1],
    [39, 2, 1],
    [18, null, 5],
    [3, 6, 5],
  ];
  const WORSE = [
    [36, 4, 5],
    [9, 3, 4],
    [29, 2, 3],
    [31, 2, 3],
    [33, 3, 5],
    [12, 1, 4],
    [37, 1, 4],
  ];

  function drawMoves() {
    const svg = $("#moves");
    const width = svg.clientWidth;
    if (!width) return;
    const narrow = width < 420;
    const [left, right] = [74, narrow ? 30 : 44];
    const x = (place) => left + ((width - left - right) * ((place ?? 9) - 1)) / 8;
    const y = (i) => 50 + i * 31 + (i >= BETTER.length ? 16 : 0);
    const height = y(BETTER.length + WORSE.length - 1) + 24;

    const columns = [1, 2, 3, 4, 5, 6, 7, 8, narrow ? "Miss" : "Missed"].map(
      (label, i) =>
        `<line x1="${x(i + 1)}" x2="${x(i + 1)}" y1="30" y2="${height - 8}" stroke="#2a313b"/>` +
        `<text x="${x(i + 1)}" y="18" text-anchor="middle" font-size="14" fill="${MUTE}">${label}</text>`,
    );
    const moves = [...BETTER, ...WORSE].map(([query, before, after], i) => {
      const better = i < BETTER.length;
      const [from, to, at] = [x(before), x(after), y(i)];
      const way = better ? -1 : 1;
      return (
        `<text x="0" y="${at + 5}" font-size="14" fill="${MUTE}">Query ${query}</text>` +
        `<line x1="${from}" x2="${to - way * 9}" y1="${at}" y2="${at}" stroke="${better ? INK : "#7d8794"}" stroke-width="2.5" ${better ? "" : 'stroke-dasharray="3 5"'}/>` +
        `<circle cx="${from}" cy="${at}" r="5.5" fill="#12151a" stroke="${MUTE}" stroke-width="1.8"/>` +
        `<path d="M${to - way * 3} ${at - 7}l${way * 10} 7l${-way * 10} 7z" fill="${better ? "#fff" : MUTE}"/>`
      );
    });
    svg.style.height = `${height}px`;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = columns.join("") + moves.join("");
  }

  /* The change in MRR with a 95% interval, from resampling the 50 queries 100,000 times. */
  const CHANGE = { low: -0.057, middle: 0.005, high: 0.066 };
  function drawInterval() {
    const svg = $("#interval");
    const width = svg.clientWidth;
    if (!width) return;
    const x = (value) => 16 + ((width - 32) * (value + 0.1)) / 0.2;
    const bar = (x1, x2, y1, y2) =>
      `<line x1="${x1}" x2="${x2}" y1="${y1}" y2="${y2}" stroke="${INK}" stroke-width="3"/>`;
    const label = (value, text) =>
      `<text x="${x(value)}" y="66" text-anchor="middle" font-size="14" fill="${MUTE}">${text}</text>`;
    svg.style.height = "74px";
    svg.setAttribute("viewBox", `0 0 ${width} 74`);
    svg.innerHTML =
      `<line x1="${x(0)}" x2="${x(0)}" y1="6" y2="48" stroke="${MUTE}" stroke-dasharray="3 4"/>` +
      bar(x(CHANGE.low), x(CHANGE.high), 27, 27) +
      bar(x(CHANGE.low), x(CHANGE.low), 19, 35) +
      bar(x(CHANGE.high), x(CHANGE.high), 19, 35) +
      `<circle cx="${x(CHANGE.middle)}" cy="27" r="7" fill="#fff"/>` +
      label(CHANGE.low, "−0.06") +
      label(0, "0") +
      label(CHANGE.high, "+0.07");
  }
  new ResizeObserver(() => {
    drawMoves();
    drawInterval();
  }).observe($("#moves"));

  /* One dot per mismatch, with the ones that got through lit and scattered evenly. */
  function drawGates() {
    for (const svg of $$("svg[data-n]")) {
      const total = Number(svg.dataset.n);
      const passed = Number(svg.dataset.hit);
      const width = svg.clientWidth;
      if (!width) continue;
      const perRow = clamp(Math.floor(width / 14), 18, 35);
      const gap = width / perRow;
      const height = Math.ceil(total / perRow) * gap;
      let seed = total;
      const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
      const lit = new Set(
        Array.from({ length: passed }, (_, i) =>
          Math.floor((i + 0.1 + 0.8 * random()) * (total / passed)),
        ),
      );
      svg.style.height = `${height}px`;
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      svg.innerHTML = Array.from({ length: total }, (_, i) => {
        const [cx, cy] = [((i % perRow) + 0.5) * gap, (Math.floor(i / perRow) + 0.5) * gap];
        return lit.has(i)
          ? `<circle cx="${cx}" cy="${cy}" r="${gap * 0.36}" fill="#fff"/>`
          : `<circle cx="${cx}" cy="${cy}" r="${gap * 0.2}" fill="#56606e"/>`;
      }).join("");
    }
  }
  new ResizeObserver(drawGates).observe($(".gates"));

  /* The page census: 100 dots, one for every hundredth of the pages. */
  {
    const [WIDTH, GAP, R] = [400, 20, 6.4];
    const GREY = "#4c5562";
    const dot = {
      picture: (x, y) => `<circle cx="${x}" cy="${y}" r="${R}" fill="#fff"/>`,
      mixed: (x, y) =>
        `<circle cx="${x}" cy="${y}" r="${R}" fill="${GREY}"/><path d="M${x} ${y - R}a${R} ${R} 0 0 0 0 ${2 * R}z" fill="#fff"/>`,
      text: (x, y) => `<circle cx="${x}" cy="${y}" r="${R}" fill="${GREY}"/>`,
      blank: (x, y) =>
        `<circle cx="${x}" cy="${y}" r="${R - 0.8}" fill="none" stroke="${GREY}" stroke-width="1.6"/>`,
    };
    const pages = [
      ...Array(27).fill("picture"),
      ...Array(4).fill("mixed"),
      ...Array(64).fill("text"),
      ...Array(5).fill("blank"),
    ];
    $("#census").setAttribute("viewBox", `0 0 ${WIDTH} ${GAP * 5}`);
    $("#census").innerHTML = pages
      .map((kind, i) => dot[kind]((Math.floor(i / 5) + 0.5) * GAP, ((i % 5) + 0.5) * GAP))
      .join("");
  }
}
