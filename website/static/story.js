/* Stories: scrolling morphs each swarm from one object to the next.
   A story with one more object than steps starts from the first while it scrolls into view. */
{
  const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x)),
    ease = (x) => {
      x = clamp(x);
      return x * x * (3 - 2 * x);
    };
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches,
    wide = () => innerWidth > 900;
  const stories = [...document.querySelectorAll(".story")].map((story) => ({
    story,
    scenes: story.dataset.scenes.split(" "),
    steps: story.querySelectorAll(".step").length,
    swarm: new Swarm(story.querySelector("canvas"), {
      count: wide() ? 3000 : 2200,
      frame: () =>
        wide() ? { x: 0.73, y: 0.52, w: 0.245, h: 0.36 } : { x: 0.5, y: 0.325, w: 0.44, h: 0.172 },
    }),
  }));
  const follow = () =>
    stories.forEach(({ story, scenes, steps, swarm }) => {
      const at = clamp(
          scenes.length - steps - story.getBoundingClientRect().top / (story.offsetHeight / steps),
          0,
          scenes.length - 1,
        ),
        i = Math.min(scenes.length - 2, Math.floor(at)),
        f = at - i;
      swarm.scrub(
        scenes[i],
        scenes[i + 1],
        calm ? +(f > 0.5) : ease((f - 0.16) / 0.62),
        "terminal",
      );
    });
  addEventListener("scroll", follow, { passive: true });
  addEventListener("resize", follow);
  follow();
  const pauses = document.querySelectorAll(".pause");
  let paused = false;
  pauses.forEach(
    (b) =>
      (b.onclick = () => {
        paused = !paused;
        stories.forEach((s) => s.swarm.pause(paused));
        pauses.forEach((p) => (p.textContent = paused ? "Play motion" : "Pause motion"));
      }),
  );
}
