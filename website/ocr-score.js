/* OCR scores, counted the way Groundly's benchmark does: words of three letters or more, repeats included. */
{
  const $ = (selector) => document.querySelector(selector);
  const PAGE =
    "Dynamic scheduling splits the loop into small chunks. Each thread asks for a new chunk when it finishes the last one. Fast threads never wait for slow ones.";

  const MISTAKES = [
    {
      name: "No mistakes",
      reading: PAGE,
      why: "Every word matches, so every score is 1.",
    },
    {
      name: "Misread letters",
      reading:
        "Dynamic schedu1ing splits the loop into srnall chunks. Each thread asks for a new chunk when it finlshes the last one. Fast threacls never wait for slow ones.",
      why: "A 1 for an l, or rn for an m, looks almost right to a person. To search it’s a different word, so every score drops.",
    },
    {
      name: "Invented sentence",
      reading: PAGE + " The compiler picks the best number of threads.",
      why: "Nothing is missing, so recall stays at 1. Precision shows that the engine made something up.",
    },
    {
      name: "Missed line",
      reading: PAGE.replace(/ Fast.*/, ""),
      why: "Everything it read is right, so precision stays at 1. Recall shows that part of the page never arrived.",
    },
    {
      name: "Mixed-up columns",
      reading:
        "Dynamic scheduling splits a new chunk when it finishes the loop into small chunks. the last one. Fast threads never Each thread asks for wait for slow ones.",
      why: "Every word is there, so recall and precision stay at 1. Only the word pairs show that it read across two columns instead of down each one.",
    },
  ];

  const isScored = (word) => [...word].length > 2;
  const wordsOf = (text) =>
    (
      text
        .normalize("NFC")
        .toLowerCase()
        .match(/[\p{L}\p{N}_]+/gu) ?? []
    ).filter(isScored);
  const pairsOf = (words) => words.slice(1).map((word, i) => `${words[i]} ${word}`);
  function tally(items) {
    const counts = new Map();
    for (const item of items) counts.set(item, (counts.get(item) ?? 0) + 1);
    return counts;
  }
  /* The share of these items that also appear in the others. */
  function share(items, others) {
    const available = tally(others);
    let found = 0;
    for (const [item, n] of tally(items)) found += Math.min(n, available.get(item) ?? 0);
    return found / items.length;
  }
  function f1(reference, reading) {
    const recall = share(reference, reading);
    const precision = share(reading, reference);
    return recall + precision ? (2 * recall * precision) / (recall + precision) : 0;
  }

  /* Mark every scored word that the other text doesn't have. */
  function marked(text, other) {
    const left = tally(wordsOf(other));
    return text.split(/([\p{L}\p{N}_]+)/u).map((piece) => {
      const word = piece.toLowerCase();
      if (!/\p{L}/u.test(piece) || !isScored(piece)) return piece;
      if (left.get(word)) {
        left.set(word, left.get(word) - 1);
        return piece;
      }
      const mark = document.createElement("mark");
      mark.textContent = piece;
      return mark;
    });
  }

  function show(index) {
    const { reading, why } = MISTAKES[index];
    const reference = wordsOf(PAGE);
    const read = wordsOf(reading);
    const scores = [
      ["Words found (recall)", share(reference, read)],
      ["Words that are right (precision)", share(read, reference)],
      ["Both together (word F1)", f1(reference, read)],
      ["Word pairs in order (bigram F1)", f1(pairsOf(reference), pairsOf(read))],
    ];
    [...$("#faults").children].forEach((button, i) =>
      button.setAttribute("aria-pressed", i === index),
    );
    $("#page").replaceChildren(...marked(PAGE, reading));
    $("#got").replaceChildren(...marked(reading, PAGE));
    $("#scores").innerHTML = scores
      .map(
        ([name, value]) =>
          `<div class="met"><span>${name}</span><b>${value.toFixed(2)}</b><i style="--v:${value * 100}%"></i></div>`,
      )
      .join("");
    $("#verdict").textContent = why;
  }

  MISTAKES.forEach(({ name }, i) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.addEventListener("click", () => show(i));
    $("#faults").append(button);
  });
  show(1);
}
