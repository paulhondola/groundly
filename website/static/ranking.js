/* The ranking: how 150 candidates become 8, and what happens when one search is missing. */
{
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const MUTE = "#a6aeba";
  const INK = "#e7eaee";

  /* An invented course. Each search ranks the same six pages, best first. */
  const TARGET = 35;
  const TITLES = {
    12: "Chunking an array",
    33: "Static scheduling",
    35: "Dynamic scheduling",
    36: "Guided scheduling",
    41: "Thread numbering",
    47: "Mandelbrot load balance",
  };
  const PAGES = Object.keys(TITLES).map(Number);
  const SEARCHES = [
    { name: "Keywords", order: [33, 35, 12, 36, 41, 47] },
    { name: "Meaning", order: [35, 36, 47, 33, 41, 12] },
    { name: "Weighted terms", short: "Terms", order: [12, 35, 33, 41, 36, 47] },
  ];
  const RERANKER = { 35: 4.1, 36: 2.6, 47: 1.2, 33: 0.9, 41: -0.6, 12: -1.8 };

  const enabled = [true, true, true];
  let rerank = true;
  let followed = TARGET;

  /* Reciprocal rank fusion: each list adds 1 / (60 + place). */
  const place = (order, page) => order.indexOf(page) + 1;
  function rank() {
    const active = SEARCHES.filter((_, i) => enabled[i]);
    const score = {};
    for (const page of PAGES)
      score[page] = active.reduce((sum, { order }) => sum + 1 / (60 + place(order, page)), 0);
    const combined = [...PAGES].sort((a, b) => score[b] - score[a] || a - b);
    const reranked = [...PAGES].sort((a, b) => RERANKER[b] - RERANKER[a]);
    return { active, score, combined, final: rerank ? reranked : combined };
  }

  function explain({ active, combined, final }) {
    const winner = final[0];
    if (rerank)
      return combined[0] === TARGET
        ? "The reranker reads the question and each passage together. It agrees with the fused order here and keeps p. 35 on top."
        : `Fusion alone put p. ${combined[0]} first. The reranker reads the question and each passage together, and moves p. 35 up from ${place(combined, TARGET)} to 1.`;
    if (active.length === 1)
      return {
        Keywords: `The words “chunk” and “work” appear most on p. ${winner}, which describes fixed assignment.`,
        Meaning: "Comparing meaning finds the right page without any shared keywords.",
        "Weighted terms": `Rare terms get extra weight, which favours p. ${winner}, about splitting an array.`,
      }[active[0].name];
    return winner === TARGET
      ? "Page 35 ranks near the top of every selected list, so its votes add up to the highest score."
      : `Page ${winner} came first in one list. Two second places score slightly less than a first and a third, so p. 35 falls to ${place(final, TARGET)}.`;
  }

  function drawChart({ active, combined, final }) {
    const svg = $("#chart");
    const width = svg.clientWidth;
    const height = svg.clientHeight;
    if (!width) return;
    const narrow = width < 520;
    const columns = [
      ...active.map(({ name, short, order }) => ({ name, short, order })),
      { name: "Combined", order: combined },
      ...(rerank ? [{ name: "Reranked", order: final }] : []),
    ];
    const side = narrow ? 34 : 70;
    const x = (column) => side + ((width - 2 * side) * column) / (columns.length - 1);
    const y = (row) => 78 + ((height - 118) * row) / 5;

    const heads = columns.map(
      ({ name, short }, i) =>
        `<text x="${x(i)}" y="34" text-anchor="middle" fill="${MUTE}" font-size="${narrow ? 13 : 15}">${narrow && short ? short : name}</text>`,
    );
    /* The followed page is drawn last, so it stays on top. */
    const inFront = [...PAGES].sort((a, b) => (a === followed) - (b === followed));
    const paths = inFront.map((page) => {
      const on = page === followed;
      const points = columns.map(({ order }, i) => [x(i), y(order.indexOf(page))]);
      let d = `M${points[0]}`;
      for (let i = 1; i < points.length; i++) {
        const middle = (points[i - 1][0] + points[i][0]) / 2;
        d += `C${middle} ${points[i - 1][1]} ${middle} ${points[i][1]} ${points[i]}`;
      }
      const places = columns.map(({ name, order }) => `${name} ${place(order, page)}`).join(", ");
      const dots = points.map(
        ([px, py]) =>
          `<circle cx="${px}" cy="${py}" r="${on ? 19 : 16}" fill="${on ? INK : "#1a1e25"}" stroke="${on ? "#12151a" : "#4a5462"}" stroke-width="${on ? 3 : 1.5}"/>` +
          `<text x="${px}" y="${py + 5}" text-anchor="middle" font-size="14" font-weight="${on ? 600 : 500}" fill="${on ? "#101318" : MUTE}">${page}</text>`,
      );
      return (
        `<g data-page="${page}"><title>p. ${page}, ${TITLES[page]}: ${places}</title>` +
        `<path d="${d}" fill="none" stroke="transparent" stroke-width="22"/>` +
        `<path d="${d}" fill="none" stroke="${on ? "#fff" : "#3d4652"}" stroke-width="${on ? 3 : 2}"/>` +
        `${dots.join("")}</g>`
      );
    });
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute(
      "aria-label",
      columns
        .map(({ name, order }) => `${name}: ${order.map((page) => `p. ${page}`).join(", ")}`)
        .join(". "),
    );
    svg.innerHTML = heads.join("") + paths.join("");
  }

  function drawOrder({ active, score, final }) {
    const sum = (page) =>
      active.map(({ order }) => `1/${60 + place(order, page)}`).join(" + ") +
      ` = ${score[page].toFixed(5)}`;
    $("#order").innerHTML = final
      .map(
        (page, i) =>
          `<li><button aria-pressed="${page === followed}" data-page="${page}"><span>${i + 1}</span><span>${TITLES[page]}, p.\u00a0${page}</span><span>${rerank ? RERANKER[page].toFixed(1) : sum(page)}</span></button></li>`,
      )
      .join("");
  }

  function update() {
    const result = rank();
    const found = place(result.final, TARGET);
    $$("[data-search]").forEach((button, i) => {
      button.setAttribute("aria-pressed", enabled[i]);
      button.disabled = enabled[i] && result.active.length === 1;
    });
    $("#rerank").setAttribute("aria-pressed", rerank);
    $("#won").textContent =
      found === 1
        ? "Page 35 comes first."
        : `Page ${result.final[0]} comes first. Page 35 is number ${found}.`;
    $("#why").textContent = explain(result);
    drawChart(result);
    drawOrder(result);
  }

  $$("[data-search]").forEach((button, i) =>
    button.addEventListener("click", () => {
      enabled[i] = !enabled[i];
      update();
    }),
  );
  $("#rerank").addEventListener("click", () => {
    rerank = !rerank;
    update();
  });
  for (const id of ["#chart", "#order"])
    $(id).addEventListener("click", (event) => {
      const hit = event.target.closest("[data-page]");
      if (!hit) return;
      followed = Number(hit.dataset.page);
      update();
      if (id === "#order") $(`#order [data-page="${followed}"]`).focus();
    });
  update();
  new ResizeObserver(() => drawChart(rank())).observe($("#chart"));

  /* 50 passages from each search, 12 to the reranker, 8 returned. The bright dot is page 35. */
  function drawFunnel() {
    const svg = $("#funnel");
    const width = svg.clientWidth;
    if (!width) return;
    const gap = Math.min(13, width / 40);
    const height = gap * 10 + 62;
    const middle = gap * 5.3;
    const grid = (count, columns, left, top, bright) =>
      Array.from({ length: count }, (_, i) => {
        const on = i === bright;
        return `<circle cx="${left + (i % columns) * gap}" cy="${top + Math.floor(i / columns) * gap}" r="${gap * (on ? 0.52 : 0.3)}" fill="${on ? "#fff" : "#7d8794"}"/>`;
      }).join("");
    const label = (x, count, text) =>
      `<text x="${x}" y="${height - 28}" text-anchor="middle" font-size="15" font-weight="600" fill="${INK}">${count}</text>` +
      `<text x="${x}" y="${height - 8}" text-anchor="middle" font-size="13" fill="${MUTE}">${text}</text>`;
    const arrow = (from, to) =>
      `<path d="M${from} ${middle}H${to - 7}" stroke="#7d8794" stroke-width="2" stroke-dasharray="2 5"/>` +
      `<path d="M${to - 8} ${middle - 5}l8 5l-8 5z" fill="#7d8794"/>`;
    const pool = width * 0.66;
    const last = width * (width < 420 ? 0.89 : 0.93);
    svg.style.height = `${height}px`;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML =
      [1, 0, 1]
        .map((bright, list) => grid(50, 5, gap * (0.6 + list * 5.7), middle - gap * 4.5, bright))
        .join("") +
      grid(12, 3, pool - gap, middle - gap * 1.5, 2) +
      grid(8, 2, last - gap * 0.5, middle - gap * 1.5, 0) +
      arrow(gap * 17.6, pool - gap * 2.2) +
      arrow(pool + gap * 2.2, last - gap * 1.7) +
      label(gap * 8.4, "50 + 50 + 50", "from each list") +
      label(pool, "12", "reranked") +
      label(last, "8", "returned");
  }
  new ResizeObserver(drawFunnel).observe($("#funnel"));
}
