import { MODE_LABEL } from "../../games.js";

// Small icons for the two ways to play: everyone in one room, or online.
const ICONS = {
  inperson: `<svg width="16" height="14" viewBox="0 0 20 17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5" cy="5" r="2.4"/><circle cx="15" cy="5" r="2.4"/><circle cx="10" cy="7.5" r="2.6" fill="currentColor" stroke="none"/><path d="M1 15c.5-3 2.2-4.2 4-4.2M19 15c-.5-3-2.2-4.2-4-4.2M5.5 16c.6-3.2 2.3-4.6 4.5-4.6s3.9 1.4 4.5 4.6"/></svg>`,
  remote: `<svg width="16" height="14" viewBox="0 0 20 17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="1.5" y="2" width="17" height="10.5" rx="2.2"/><path d="M7 16h6M10 12.5V16"/><circle cx="10" cy="7.2" r="2.2"/></svg>`,
};

export function modeIconHtml(mode) {
  return `<span class="hub-mode-ic">${ICONS[mode] || ""}</span>`;
}

export function modeLabel(mode) {
  return MODE_LABEL[mode] || "";
}
