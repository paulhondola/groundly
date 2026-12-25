/** "1 question" or "{n} questions". */
export function questionCount(n: number): string {
  return `${n} ${n === 1 ? "question" : "questions"}`;
}
