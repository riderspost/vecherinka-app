// The hat and the slips of paper. Pure drawing, no game logic.

const HAT_SVG = `
<svg class="hat-svg" viewBox="0 0 200 150" aria-hidden="true">
  <defs>
    <linearGradient id="hatBody" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#8a5cff"/><stop offset="1" stop-color="#d946ef"/></linearGradient>
    <linearGradient id="hatBrim" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6d45d6"/><stop offset="1" stop-color="#4a2ea8"/></linearGradient>
  </defs>
  <ellipse cx="100" cy="124" rx="92" ry="20" fill="url(#hatBrim)"/>
  <path d="M48 120 L56 26 Q58 14 72 14 L128 14 Q142 14 144 26 L152 120 Z" fill="url(#hatBody)"/>
  <ellipse cx="100" cy="16" rx="30" ry="7" fill="#2a1a63" opacity=".85"/>
  <path d="M51 100 L149 100 L150.5 114 Q100 126 49.5 114 Z" fill="#ff5da2"/>
</svg>`;

// The hat. `slips` papers keep falling into it (for "words are being written"
// and "the hat is being shuffled"); `shake` makes the hat jiggle.
export function hatArt({ slips = 0, shake = false, small = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "hat-art" + (small ? " small" : "") + (shake ? " shake" : "");
  const papers = Array.from({ length: slips }, (_, i) => {
    const left = 18 + ((i * 53) % 64);
    const delay = (i * 0.37).toFixed(2);
    const rot = ((i * 37) % 50) - 25;
    return `<i class="hat-slip" style="left:${left}%;animation-delay:${delay}s;--rot:${rot}deg"></i>`;
  }).join("");
  wrap.innerHTML = `<div class="hat-slips">${papers}</div>${HAT_SVG}`;
  return wrap;
}
