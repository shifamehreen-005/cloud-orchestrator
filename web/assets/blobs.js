// The little helpers: You, Planner, Guard, Worker and your cloud.
// These drawings are fixed text from this file. Nothing from the server goes in.

const PARTS = {
  you: `<path d="M22 96C12 66 22 30 58 30s48 34 40 66z" fill="#ffffff"/><circle cx="48" cy="60" r="4.5" fill="#14213d" stroke="none"/><circle cx="72" cy="60" r="4.5" fill="#14213d" stroke="none"/><path d="M53 71c4 5 10 5 14 0" fill="none"/><path d="M86 6h26v18H98l-8 8v-8h-4z" fill="#fff0c9"/>`,
  planner: `<path d="M18 96C6 70 20 40 40 36c10-16 38-12 44 4 22 6 26 34 16 56z" fill="#ffd166"/><circle cx="48" cy="64" r="4.5" fill="#14213d" stroke="none"/><circle cx="72" cy="64" r="4.5" fill="#14213d" stroke="none"/><path d="M53 75c4 5 10 5 14 0" fill="none"/><path d="M92 40l16-22 8 6-16 22-10 4z" fill="#ffffff"/><path d="M42 50l10-3M68 47l10 3" fill="none"/>`,
  guard: `<path d="M20 96V54c0-20 18-30 40-30s40 10 40 30v42z" fill="#7fa8ff"/><circle cx="48" cy="60" r="4.5" fill="#14213d" stroke="none"/><circle cx="72" cy="60" r="4.5" fill="#14213d" stroke="none"/><path d="M53 71c4 5 10 5 14 0" fill="none"/><path d="M22 36c4-20 20-26 38-26s34 6 38 26z" fill="#1d56db"/><path d="M14 37h92" fill="none"/><path d="M88 66l12-4 12 4c0 14-4 20-12 24-8-4-12-10-12-24z" fill="#7bd3b2"/><path d="M95 76l4 4 7-8" fill="none"/>`,
  worker: `<path d="M14 96c-6-26 8-52 44-52s52 24 46 52z" fill="#ff8a5b"/><circle cx="48" cy="70" r="4.5" fill="#14213d" stroke="none"/><circle cx="72" cy="70" r="4.5" fill="#14213d" stroke="none"/><path d="M53 81c4 5 10 5 14 0" fill="none"/><path d="M30 46c2-18 14-24 28-24s26 6 28 24z" fill="#ffb703"/><path d="M22 47h74" fill="none"/><rect x="86" y="66" width="28" height="24" rx="3" fill="#46b78c"/>`,
  cloud: `<path d="M28 92C10 92 6 66 26 62c0-28 38-34 46-12 24-6 36 14 28 26 4 10-4 16-12 16z" fill="#dcecff"/><circle cx="48" cy="70" r="4.5" fill="#14213d" stroke="none"/><circle cx="72" cy="70" r="4.5" fill="#14213d" stroke="none"/><path d="M53 81c4 5 10 5 14 0" fill="none"/><rect x="20" y="8" width="24" height="18" rx="3" fill="#ffd166"/><rect x="48" y="8" width="24" height="18" rx="3" fill="#ff8a5b"/><rect x="76" y="8" width="24" height="18" rx="3" fill="#46b78c"/>`,
};

const NAMES = { you: "You", planner: "Planner", guard: "Guard", worker: "Worker", cloud: "Your Google Cloud" };

/** An SVG element for one helper. `busy` makes it bob. */
export function blob(who, width = 104, busy = false) {
  const height = Math.round((width * 104) / 120);
  const text = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 104" width="${width}" height="${height}" class="blob${busy ? " busy" : ""}" role="img" aria-label="${NAMES[who]} blob"><g stroke="#14213d" stroke-width="4" stroke-linejoin="round" stroke-linecap="round">${PARTS[who]}</g></svg>`;
  return document.importNode(new DOMParser().parseFromString(text, "image/svg+xml").documentElement, true);
}

/** Fills every <span data-blob="planner" data-size="84"> under `root`. */
export function placeBlobs(root = document) {
  for (const spot of root.querySelectorAll("[data-blob]")) {
    spot.replaceChildren(blob(spot.dataset.blob, Number(spot.dataset.size) || 104));
  }
}
