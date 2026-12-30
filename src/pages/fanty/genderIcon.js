// One drawing of the male / female sign for every place in Fanty.
// Plain text glyphs (♂ ♀) look different on every phone: some turn into
// colour emoji, some sit low in the line. An SVG that inherits the text
// colour looks the same everywhere.
const MALE =
  '<circle cx="10" cy="14" r="6"/><path d="M14.5 9.5 21 3M15 3h6v6"/>';
const FEMALE =
  '<circle cx="12" cy="9" r="6"/><path d="M12 15v7M8.5 19h7"/>';

export function genderIconSvg(gender) {
  const body = gender === "m" ? MALE : FEMALE;
  return `<svg class="gender-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`;
}
