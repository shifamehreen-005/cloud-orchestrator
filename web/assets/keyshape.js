// What a key looks like. A copy of the two patterns in orchestrator_core/secrecy.py (a test
// compares them), because the page has to check before anything is sent.

const PATTERNS = [
  String.raw`(?<![A-Za-z0-9])(?:AIza[\w-]{16,}|AQ\.[\w-]{10,}|ya29\.[\w.-]{6,}|4/0A[\w-]{10,}|1//0[\w-]{10,})`,
  String.raw`-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)|(?<![A-Za-z0-9])(?:gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}|xox[a-z]-[\w-]{8,}|xapp-[\w-]{8,}|(?:AKIA|ASIA)[0-9A-Z]{12,}|(?:sk|rk|pk)_(?:live|test)_\w{8,}|sk-[\w-]{16,}|SG\.[\w-]{8,}\.[\w-]{8,}|npm_\w{20,}|GOCSPX-[\w-]{8,}|eyJ[\w-]{5,}\.[\w-]{5,}(?:\.[\w-]*)?)|(?<=hooks\.slack\.com/services/)[\w/]+`,
].map((source) => new RegExp(source, "s"));

export const KEY_WARNING = "That looks like a key. Keys go on the Connect step.";
export const looksLikeKey = (text) => PATTERNS.some((pattern) => pattern.test(String(text ?? "")));
