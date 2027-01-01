// What a key looks like. A copy of the patterns in orchestrator_core/secrecy.py (a test
// compares them), because the page has to check before anything is sent.

const PATTERNS = [
  String.raw`(?<![A-Za-z0-9])(?:AIza[\w-]{16,}|AQ\.[\w-]{10,}|ya29\.[\w.-]{6,}|4/0A[\w-]{10,}|1//0[\w-]{10,})`,
  String.raw`-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)|(?<![A-Za-z0-9])(?:gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}|xox[a-z]-[\w-]{8,}|xapp-[\w-]{8,}|(?:AKIA|ASIA)[0-9A-Z]{12,}|(?:sk|rk|pk)_(?:live|test)_\w{8,}|sk-[\w-]{16,}|SG\.[\w-]{8,}\.[\w-]{8,}|npm_\w{20,}|GOCSPX-[\w-]{8,}|eyJ[\w-]{5,}\.[\w-]{5,}(?:\.[\w-]*)?)|(?<=hooks\.slack\.com/services/)[\w/]+|(?<![\w/+=.-])(?=[A-Za-z0-9/+]*[a-z])(?=[A-Za-z0-9/+]*[A-Z])(?=[A-Za-z0-9/+]*[0-9])[A-Za-z0-9/+]{40}(?![\w/+=.-])`,
].map((source) => new RegExp(source, "s"));
// Looked for in the text without its spaces, in case a paste broke the key up or stuck it to a word.
const GLUED = new RegExp([
  String.raw`AIza[A-Za-z0-9_-]{31,}|ya29\.[A-Za-z0-9_-]{30,}`,
][0]);

export const KEY_WARNING = "That looks like a key. Keys go on the Connect step.";
export const looksLikeKey = (text) => PATTERNS.some((pattern) => pattern.test(String(text ?? "")))
  || GLUED.test(String(text ?? "").replace(/[\s\p{Cf}]/gu, ""));
