const enc = encodeURIComponent;

/** Build the inline material route for a linked file, optionally jumping to a 1-based page. */
export function materialHref(
  subject: string,
  source: string,
  relativePath: string,
  page: number | null,
): string {
  const path = relativePath.split("/").map(enc).join("/");
  const base = `/s/${enc(subject)}/materials/${enc(source)}/${path}`;
  return page !== null ? `${base}#page=${page}` : base;
}

/** True when the relative path or filename ends with `.pdf` (case-insensitive). */
export function isPdf(relativePath: string): boolean {
  return relativePath.toLowerCase().endsWith(".pdf");
}
