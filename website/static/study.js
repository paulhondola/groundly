/* The practice question, the mastery badge and the drawing on the slide. */
{
  const $ = (selector) => document.querySelector(selector);

  const QUESTIONS = [
    {
      tab: "Single choice",
      type: "radio",
      text: "With <code>schedule(dynamic, 4)</code>, how are loop iterations given to threads?",
      options: [
        "Split into equal blocks, one per thread, before the loop starts",
        "Handed out four at a time to whichever thread is free next",
        "Dealt four at a time in a fixed rotation",
        "Chosen at run time from an environment variable",
      ],
      right: [1],
      why: "A thread asks for four more iterations each time it finishes. A fixed rotation would be static scheduling with a chunk size of four.",
    },
    {
      tab: "Multi-select",
      type: "checkbox",
      text: "Which two are true of <code>schedule(dynamic, 4)</code>?",
      options: [
        "Every thread runs the same number of chunks",
        "A full chunk has four iterations",
        "The assignment is fixed before the loop starts",
        "A thread can take another chunk once it finishes one",
      ],
      right: [1, 3],
      why: "Four sets the chunk size. Threads that finish early take more chunks, so totals differ from thread to thread.",
    },
    {
      tab: "Written",
      text: "Why does dynamic scheduling help when some iterations take much longer than others?",
      why: "A thread that finishes early can take more work while the others are still busy, so less time is spent waiting at the end of the loop.",
    },
  ];

  /* Mastery needs nine of the last ten answers right. The oldest answer here is a miss,
     so one right answer is enough to get there. */
  const NEEDED = 9;
  let answers = [0, 1, 1, 1, 1, 1, 1, 1, 1, 0];
  let answeredHere = false;
  let mastered = false;

  const badge = new Swarm($("#badge"), {
    object: "question",
    count: 700,
    frame: () => ({ x: 0.5, y: 0.5, w: 0.44, h: 0.42 }),
  });

  function showMastery() {
    const correct = answers.filter(Boolean).length;
    const now = correct >= NEEDED;
    $("#ten").replaceChildren(
      ...answers.map((ok, i) => {
        const mark = document.createElement("i");
        mark.textContent = ok ? "✓" : "✕";
        mark.classList.toggle("ok", Boolean(ok));
        mark.classList.toggle("new", answeredHere && i === answers.length - 1);
        return mark;
      }),
    );
    $("#ten").setAttribute("aria-label", `Last ten answers, oldest first: ${correct} correct`);
    $("#mastery").textContent = now
      ? `Mastered: ${correct} of the last 10 correct`
      : `${correct} of the last 10 correct. Mastered at ${NEEDED}.`;
    if (now !== mastered) badge.show(now ? "check" : "question");
    mastered = now;
  }

  let current = 0;
  let submitted = false;

  const optionRow = (type) => (label, i) =>
    `<label class="opt" for="o${i}"><input id="o${i}" name="answer" type="${type}" value="${i}"><span>${label}</span></label>`;

  function ask(index) {
    current = index;
    submitted = false;
    const question = QUESTIONS[index];
    [...$("#tabs").children].forEach((tab, i) => tab.setAttribute("aria-pressed", i === index));
    $("#field").disabled = false;
    $("#field").innerHTML =
      `<legend>${question.text}</legend>` +
      (question.options
        ? question.options.map(optionRow(question.type)).join("")
        : '<textarea id="written" name="answer" aria-label="Your answer" placeholder="Explain it in your own words"></textarea>');
    $("#check").textContent = question.options ? "Check answer" : "Submit answer";
    $("#check").disabled = true;
    $("#say").textContent = "";
    $("#slide").hidden = true;
    $("#wait").hidden = false;
  }

  const given = () => new FormData($("#form")).getAll("answer").filter((value) => value.trim());

  function say(verdict, detail) {
    const lead = document.createElement("b");
    lead.textContent = verdict + " ";
    $("#say").replaceChildren(lead, detail);
  }

  function mark(question, answer) {
    const ok = answer.join() === question.right.join();
    answers = [...answers.slice(1), Number(ok)];
    answeredHere = true;
    showMastery();
    say(ok ? "✓ Correct." : "✕ Not quite.", question.why);
    for (const i of question.right) {
      const row = $(`#o${i}`).parentNode;
      const label = document.createElement("span");
      label.className = "mk";
      label.textContent = "✓ Right answer";
      row.classList.add("right");
      row.append(label);
    }
  }

  $("#form").addEventListener("input", () => ($("#check").disabled = !given().length));
  $("#form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (submitted) {
      ask(current);
      $("#field").querySelector("input, textarea").focus({ preventScroll: true });
      return;
    }
    const question = QUESTIONS[current];
    if (question.options) mark(question, given());
    else
      say(
        "Waiting for your agent’s review.",
        `It won’t count towards mastery until then. Reference answer: ${question.why}`,
      );
    submitted = true;
    $("#field").disabled = true;
    $("#check").textContent = "Try again";
    $("#wait").hidden = true;
    $("#slide").hidden = false;
  });

  QUESTIONS.forEach((question, i) => {
    const tab = document.createElement("button");
    tab.type = "button";
    tab.textContent = question.tab;
    tab.addEventListener("click", () => ask(i));
    $("#tabs").append(tab);
  });
  showMastery();
  ask(0);

  /* The slide's drawing: twelve chunks, each handed to whichever thread is free first. */
  const COSTS = [5, 2, 3, 8, 2, 3, 4, 2, 3, 2, 4, 3];
  const THREADS = 4;
  const LANE = 36;

  function drawLanes() {
    const svg = $("#lanes");
    const width = svg.clientWidth;
    if (!width) return;
    const narrow = width < 480;
    const left = narrow ? 26 : 76;
    const unit = (width - left) / 13;
    const freeAt = Array(THREADS).fill(0);
    let out = "";
    COSTS.forEach((cost, i) => {
      const thread = freeAt.indexOf(Math.min(...freeAt));
      const x = left + freeAt[thread] * unit;
      const w = cost * unit - (narrow ? 2 : 3);
      const first = i < THREADS;
      freeAt[thread] += cost;
      out += `<rect x="${x}" y="${6 + thread * LANE}" width="${w}" height="28" rx="4" fill="${first ? "#aeb7c3" : "#14171c"}"/>`;
      out += `<text x="${x + w / 2}" y="${25 + thread * LANE}" text-anchor="middle" fill="${first ? "#14171c" : "#fff"}" font-size="14" font-weight="500">${i + 1}</text>`;
    });
    for (let t = 0; t < THREADS; t++)
      out += `<text x="0" y="${25 + t * LANE}" font-size="14" fill="#4b5461">${narrow ? "T" : "Thread "}${t}</text>`;
    svg.setAttribute("viewBox", `0 0 ${width} 148`);
    svg.innerHTML = out;
  }
  new ResizeObserver(drawLanes).observe($("#lanes"));
}
