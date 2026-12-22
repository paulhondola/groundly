/* Pinned scenes: a canvas stays in place while scrolling plays it, with one line of text at a time.
   With reduced motion there is one finished picture, and every line is listed. */
{
  const clamp = (x, low = 0, high = 1) => Math.max(low, Math.min(high, x));
  const ease = (x) => ((x = clamp(x)), x * x * (3 - 2 * x));
  const mix = (a, b, f) => a + (b - a) * f;

  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (calm) document.documentElement.classList.add("calm");

  /* beats: [start, text] pairs. still: the moment shown with reduced motion.
     draw gets the canvas context, its size, whether it is narrow, and the time from 0 to 1. */
  function pinnedScene(section, { beats, still, draw }) {
    const canvas = section.querySelector("canvas");
    const line = section.querySelector(".beat");
    const c = canvas.getContext("2d");

    const list = document.createElement("ol");
    list.className = "beats";
    for (const [, text] of beats) {
      const item = document.createElement("li");
      item.textContent = text;
      list.append(item);
    }
    line.after(list);

    function paint() {
      const W = canvas.clientWidth;
      const H = canvas.clientHeight;
      if (!W || !H) return;
      const scrolled = -section.getBoundingClientRect().top / (section.offsetHeight - innerHeight);
      const t = calm ? still : clamp(scrolled);
      const scale = Math.min(2, devicePixelRatio || 1);
      if (canvas.width !== Math.round(W * scale) || canvas.height !== Math.round(H * scale)) {
        canvas.width = Math.round(W * scale);
        canvas.height = Math.round(H * scale);
      }
      c.setTransform(scale, 0, 0, scale, 0, 0);
      c.clearRect(0, 0, W, H);
      c.fillStyle = c.strokeStyle = "#e7eaee";
      draw({ c, W, H, small: W < 700, t });
      const text = beats.findLast(([start]) => start <= t)[1];
      if (line.textContent !== text) line.textContent = text;
    }

    let waiting = false;
    function repaint() {
      if (waiting) return;
      waiting = true;
      requestAnimationFrame(() => {
        waiting = false;
        const { top, bottom } = section.getBoundingClientRect();
        if (bottom > -50 && top < innerHeight + 50) paint();
      });
    }
    addEventListener("scroll", repaint, { passive: true });
    new ResizeObserver(paint).observe(canvas);
    document.fonts.ready.then(paint);
  }

  Object.assign(window, { clamp, ease, mix, pinnedScene });
}
