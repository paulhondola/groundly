/** A colour of the theme in app.css, for a canvas, which can't read CSS variables itself. */
export function colour(name: "ink" | "bg"): string {
  return getComputedStyle(document.documentElement).getPropertyValue(`--color-${name}`);
}
