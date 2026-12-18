// The hat and the slips of paper. Pure drawing, no game logic.
// The hat is turned upside down, like in the real game: brim on top, the
// slips lie inside it and new ones keep falling in.

let hatCounter = 0;

const slip = (x, y, rot, cls = "", delay = 0, w = 22, h = 28) =>
  `<g transform="translate(${x} ${y})"><g class="${cls}" style="--r:${rot}deg;animation-delay:${delay}s;transform:rotate(${rot}deg)">` +
  `<rect x="${-w / 2}" y="${-h}" width="${w}" height="${h}" rx="3" fill="#fff7e6"/>` +
  `<path d="M${-w / 2 + 4} ${-h + 8}h${w - 8}M${-w / 2 + 4} ${-h + 13}h${w - 8}M${-w / 2 + 4} ${-h + 18}h${(w - 8) * 0.6}" stroke="#c9b79a" stroke-width="2" stroke-linecap="round"/></g></g>`;

function hatSvg(id, falling) {
  // slips that fall in one after another; all of them are cut off at the hat's opening
  const fall = Array.from({ length: falling }, (_, i) => {
    const x = 74 + ((i * 23) % 52);
    const rot = ((i * 37) % 50) - 25;
    return slip(x, 44, rot, "hat-fall", (i * 0.8).toFixed(2));
  }).join("");
  return `
<svg class="hat-svg" viewBox="0 -50 200 210" aria-hidden="true"><defs>
<linearGradient id="hb${id}" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#5b36c8"/><stop offset=".3" stop-color="#9b6bff"/><stop offset=".55" stop-color="#b24fe8"/><stop offset="1" stop-color="#7a2fb8"/></linearGradient>
<linearGradient id="hr${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#9a74f5"/><stop offset="1" stop-color="#5a38c4"/></linearGradient>
<linearGradient id="hp${id}" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#d63d86"/><stop offset=".35" stop-color="#ff7ab8"/><stop offset="1" stop-color="#ff5da2"/></linearGradient>
<radialGradient id="hi${id}" cx=".5" cy=".3" r=".8"><stop offset="0" stop-color="#2a1666"/><stop offset="1" stop-color="#0b0524"/></radialGradient>
<clipPath id="hc${id}"><rect x="20" y="-70" width="160" height="112"/></clipPath>
<filter id="hl${id}"><feGaussianBlur stdDeviation="3"/></filter><filter id="hs${id}"><feGaussianBlur stdDeviation="1.5"/></filter></defs>
<ellipse cx="100" cy="138" rx="56" ry="8" fill="#000" opacity=".5" filter="url(#hl${id})"/>
<path d="M48 44 L58 122 Q60 134 74 134 L126 134 Q140 134 142 122 L152 44 Z" fill="url(#hb${id})"/>
<path d="M66 120 L60 62" stroke="#fff" stroke-opacity=".28" stroke-width="6" stroke-linecap="round" filter="url(#hs${id})"/>
<path d="M54 82 Q100 100 146 82 L147 98 Q100 116 53 98Z" fill="url(#hp${id})"/>
<path d="M54 82 Q100 100 146 82" fill="none" stroke="#fff" stroke-opacity=".4" stroke-width="1.4"/>
<ellipse cx="100" cy="46" rx="94" ry="21" fill="#3a2090"/>
<ellipse cx="100" cy="41" rx="94" ry="21" fill="url(#hr${id})"/>
<ellipse cx="100" cy="41" rx="94" ry="21" fill="none" stroke="#d8c9ff" stroke-opacity=".5" stroke-width="1.4"/>
<ellipse cx="100" cy="41" rx="54" ry="12" fill="#6a45d6"/><ellipse cx="100" cy="41" rx="50" ry="10" fill="url(#hi${id})"/>
<g clip-path="url(#hc${id})">${slip(72, 44, -16)}${slip(100, 45, 6)}${slip(126, 44, 22)}${slip(88, 44, -4, "", 0, 20, 26)}${slip(112, 44, 14, "", 0, 20, 26)}${fall}</g>
<path d="M46 41 A54 12 0 0 0 154 41" fill="none" stroke="#7a56e6" stroke-width="5"/>
<path d="M48 39.5 A52 11 0 0 0 152 39.5" fill="none" stroke="#e3d6ff" stroke-opacity=".55" stroke-width="1.4"/>
</svg>`;
}

// The hat. `slips` papers keep falling into it (for "words are being written"
// and "the hat is being shuffled"); `shake` makes the hat jiggle.
export function hatArt({ slips = 0, shake = false, small = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "hat-art" + (small ? " small" : "") + (shake ? " shake" : "");
  wrap.innerHTML = hatSvg(++hatCounter, small ? 0 : Math.min(slips, 4));
  return wrap;
}
