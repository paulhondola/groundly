export function boxes(text) {
  let fence = "";
  const marks = [];
  const body = text.split("\n").map((line) => {
    const marker = line.match(/^\s*(`{3,}|~{3,})/);
    if (marker) {
      if (!fence) fence = marker[1];
      else if (line.trim().startsWith(fence) && line.trim() === marker[1]) fence = "";
      return line;
    }
    return fence ? line : line.replace(/^(\s*[-*+] \[)([ xX])(\]\s)/, (_, a, mark, b) => {
      marks.push(mark.toLowerCase() === "x");
      return a + " " + b;
    });
  }).join("\n");
  return { body, marks };
}
