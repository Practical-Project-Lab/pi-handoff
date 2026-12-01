/** git diff style output: headers ("--- / +++"), context ("  "), removed or changed ("- ", red), new ("+ ", green), hunks ("@@", cyan). */

export interface DiffLine {
	op: "=" | " " | "-" | "+" | "@";
	text: string;
}

export const header = (text: string): DiffLine => ({ op: "=", text });
export const ctxLine = (text: string): DiffLine => ({ op: " ", text });
export const removed = (text: string): DiffLine => ({ op: "-", text });
export const added = (text: string): DiffLine => ({ op: "+", text });
export const hunk = (text: string): DiffLine => ({ op: "@", text });

const COLOR: Record<DiffLine["op"], string> = { "=": "", " ": "", "-": "\x1b[31m", "+": "\x1b[32m", "@": "\x1b[36m" };
const RESET_FG = "\x1b[39m"; // foreground only: keeps whatever style the UI wraps the text in

/** One string per line; colored when `color` (a UI, or a terminal on stderr). */
export function paint(lines: DiffLine[], color: boolean): string[] {
	return lines.map(({ op, text }) => {
		const line = op === "@" ? `@@ ${text} @@` : op === "=" ? text : `${op} ${text}`;
		return color && COLOR[op] ? `${COLOR[op]}${line}${RESET_FG}` : line;
	});
}

/** Line diff of two lists (longest common subsequence): what was removed from `a` and added in `b`. */
export function lineDiff(a: string[], b: string[]): DiffLine[] {
	const n = a.length;
	const m = b.length;
	const lcs = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
	for (let i = n - 1; i >= 0; i--)
		for (let j = m - 1; j >= 0; j--) lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
	const out: DiffLine[] = [];
	let i = 0;
	let j = 0;
	while (i < n || j < m) {
		if (i < n && j < m && a[i] === b[j]) {
			out.push(ctxLine(a[i]));
			i++;
			j++;
		} else if (j < m && (i === n || lcs[i][j + 1] >= lcs[i + 1][j])) out.push(added(b[j++]));
		else out.push(removed(a[i++]));
	}
	return out;
}
