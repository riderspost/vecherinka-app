import { api } from "./api.js";
import { escapeHtml } from "./utils.js";
import { createImageCropper } from "./imageCropper.js";

// An emoji avatar sits on a coloured circle. The colour travels inside the
// avatar value as "emoji|#rrggbb" (the server only accepts these colours).
export const AVATAR_COLORS = ["#ff5da2", "#ff9a3c", "#36d1dc", "#8a5cff", "#5dffa7", "#ffd23f"];

const CATEGORIES = [
  { id: "animals", label: "Звери", emojis: ["🦊", "🐸", "🐼", "🐵", "🐶", "🐱", "🦁", "🐯", "🐨", "🐰", "🐻", "🦄"] },
  { id: "food", label: "Еда", emojis: ["🍕", "🍔", "🍩", "🍉", "🌮", "🍪", "🍣", "🥑", "🍿", "🍒", "🥐", "🧁"] },
  { id: "faces", label: "Лица", emojis: ["🙂", "😎", "🥳", "🤡", "👻", "🤖", "👽", "🧙", "🧛", "😈", "🥸", "🤠"] },
  { id: "things", label: "Вещи", emojis: ["🚀", "🎮", "⚡", "🌈", "🔥", "👑", "🍺", "🎲", "🎧", "⚽", "🎸", "🏆"] },
];

// "🦊|#ff9a3c" -> { emoji: "🦊", color: "#ff9a3c" }
export function parseAvatarValue(value) {
  const text = value == null ? "" : String(value);
  const i = text.indexOf("|");
  if (i < 0) return { emoji: text, color: null };
  return { emoji: text.slice(0, i), color: text.slice(i + 1) || null };
}

function safeColor(color) {
  return color && /^#[0-9a-f]{6}$/i.test(color) ? color : null;
}

export function createAvatarPicker(initial, takenEmojis) {
  const taken = new Set(takenEmojis || []);
  const allEmojis = CATEGORIES.flatMap((c) => c.emojis);
  const fallback = allEmojis.find((e) => !taken.has(e)) || allEmojis[0];

  const initialIsPhoto = initial && initial.avatarType === "photo";
  const initialParts = initialIsPhoto ? { emoji: "", color: null } : parseAvatarValue(initial && initial.avatarValue);
  const state = {
    avatarType: initialIsPhoto ? "photo" : "emoji",
    photo: initialIsPhoto ? initial.avatarValue : null,
    emoji: initialParts.emoji || fallback,
    color: safeColor(initialParts.color) || AVATAR_COLORS[0],
    uploading: false,
  };
  let category = Math.max(
    0,
    CATEGORIES.findIndex((c) => c.emojis.includes(state.emoji))
  );

  const wrap = document.createElement("div");
  wrap.className = "avatar-picker";

  // preview with a camera badge for an own photo
  const previewRow = document.createElement("div");
  previewRow.className = "avatar-preview-row";
  const preview = document.createElement("div");
  preview.className = "avatar-preview";
  const cam = document.createElement("label");
  cam.className = "avatar-cam";
  cam.title = "Своё фото";
  cam.innerHTML = `<span aria-hidden="true">📷</span>`;
  const uploadInput = document.createElement("input");
  uploadInput.type = "file";
  uploadInput.accept = "image/*";
  uploadInput.style.display = "none";
  cam.appendChild(uploadInput);
  previewRow.appendChild(preview);
  previewRow.appendChild(cam);
  wrap.appendChild(previewRow);

  const tabs = document.createElement("div");
  tabs.className = "avatar-tabs";
  tabs.setAttribute("role", "tablist");
  wrap.appendChild(tabs);

  const grid = document.createElement("div");
  grid.className = "emoji-grid";
  wrap.appendChild(grid);

  const colors = document.createElement("div");
  colors.className = "avatar-colors";
  wrap.appendChild(colors);

  const photoNote = document.createElement("button");
  photoNote.type = "button";
  photoNote.className = "avatar-photo-note";
  photoNote.textContent = "Вернуться к эмодзи";
  photoNote.addEventListener("click", () => {
    state.avatarType = "emoji";
    renderAll();
  });
  wrap.appendChild(photoNote);

  function renderPreview() {
    if (state.avatarType === "photo" && state.photo) {
      preview.style.background = "";
      preview.innerHTML = `<img src="/uploads/${escapeHtml(state.photo)}" alt="avatar" />`;
    } else {
      preview.style.background = state.color;
      preview.textContent = state.emoji;
    }
  }

  function renderTabs() {
    tabs.innerHTML = "";
    CATEGORIES.forEach((c, i) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "avatar-tab";
      btn.textContent = c.label;
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(i === category));
      btn.addEventListener("click", () => {
        category = i;
        renderTabs();
        renderGrid();
      });
      tabs.appendChild(btn);
    });
  }

  function renderGrid() {
    grid.innerHTML = "";
    CATEGORIES[category].emojis.forEach((emoji) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "emoji-btn";
      btn.textContent = emoji;
      const isTaken = taken.has(emoji);
      if (isTaken) {
        btn.disabled = true;
        btn.classList.add("emoji-taken");
        btn.title = "Этот эмодзи уже занят другим игроком";
      }
      if (state.avatarType === "emoji" && emoji === state.emoji) btn.classList.add("selected");
      btn.addEventListener("click", () => {
        state.avatarType = "emoji";
        state.emoji = emoji;
        renderAll();
      });
      grid.appendChild(btn);
    });
  }

  function renderColors() {
    colors.innerHTML = "";
    AVATAR_COLORS.forEach((color) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "avatar-color";
      btn.style.background = color;
      btn.setAttribute("aria-label", "Цвет фона");
      btn.setAttribute("aria-pressed", String(color === state.color));
      btn.addEventListener("click", () => {
        state.color = color;
        state.avatarType = "emoji";
        renderAll();
      });
      colors.appendChild(btn);
    });
  }

  function renderAll() {
    renderPreview();
    renderGrid();
    renderColors();
    photoNote.hidden = state.avatarType !== "photo";
  }

  // The player picks which round part of the photo becomes the avatar.
  // Resolves to a square JPEG file, or null when they cancel.
  function chooseArea(file) {
    return new Promise((resolve) => {
      const cropper = createImageCropper({
        aspect: 1,
        outWidth: 512,
        outHeight: 512,
        shape: "circle",
        previewWidth: 64,
        previewLabel: "Так будет в игре:",
        hint: "Двигайте круг по фото и меняйте его размер.",
      });
      const overlay = document.createElement("div");
      overlay.className = "avatar-crop-overlay";
      overlay.innerHTML = `<div class="avatar-crop-dialog" role="dialog" aria-modal="true" aria-label="Область фото">
        <h3>Выберите область фото</h3>
        <div class="avatar-crop-body"></div>
        <div class="avatar-crop-actions">
          <button type="button" class="btn" data-act="cancel">Отмена</button>
          <button type="button" class="btn btn-primary" data-act="ok">Готово</button>
        </div></div>`;
      overlay.querySelector(".avatar-crop-body").appendChild(cropper.element);
      const ok = overlay.querySelector('[data-act="ok"]');
      const note = document.createElement("p");
      note.className = "crop-hint";
      note.hidden = true;
      cropper.element.appendChild(note);
      function close(result) {
        cropper.destroy();
        overlay.remove();
        resolve(result);
      }
      overlay.querySelector('[data-act="cancel"]').addEventListener("click", () => close(null));
      ok.addEventListener("click", async () => {
        if (!cropper.hasImage()) return;
        ok.disabled = true;
        try {
          const blob = await cropper.getBlob();
          close(new File([blob], "avatar.jpg", { type: "image/jpeg" }));
        } catch (e) {
          ok.disabled = false;
          note.textContent = e.message;
          note.hidden = false;
        }
      });
      document.body.appendChild(overlay);
      cropper.load(file).catch((e) => {
        note.textContent = e.message;
        note.hidden = false;
        ok.disabled = true;
      });
    });
  }

  uploadInput.addEventListener("change", async () => {
    const picked = uploadInput.files[0];
    uploadInput.value = "";
    if (!picked) return;
    const file = await chooseArea(picked);
    if (!file) return;
    state.uploading = true;
    cam.classList.add("uploading");
    try {
      const res = await api.uploadAvatar(file);
      state.avatarType = "photo";
      state.photo = res.filename;
      renderAll();
    } catch (e) {
      alert("Не удалось загрузить фото: " + e.message);
    } finally {
      state.uploading = false;
      cam.classList.remove("uploading");
    }
  });

  renderTabs();
  renderAll();

  return {
    element: wrap,
    getValue: () =>
      state.avatarType === "photo" && state.photo
        ? { avatarType: "photo", avatarValue: state.photo }
        : { avatarType: "emoji", avatarValue: `${state.emoji}|${state.color}` },
    isUploading: () => state.uploading,
  };
}

function coloredEmojiHtml(emoji, color) {
  return `<span class="avatar-emoji avatar-colored" style="background:${color}">${escapeHtml(emoji)}</span>`;
}

export function avatarHtml(player) {
  if (player.avatarType === "photo") {
    warmPhoto(player.avatarValue);
    return `<img class="avatar-img" decoding="sync" src="/uploads/${escapeHtml(player.avatarValue)}" alt="${escapeHtml(
      player.name
    )}" />`;
  }
  const { emoji, color } = parseAvatarValue(player.avatarValue);
  const c = safeColor(color);
  return c ? coloredEmojiHtml(emoji, c) : `<span class="avatar-emoji">${escapeHtml(emoji)}</span>`;
}

// DOM-element (not string) version, for call sites that re-render on a poll
// loop. Rebuilding an avatar from an HTML string on every tick forces the
// browser to load a fresh <img> each time — invisible for the bundled emoji
// spans, but a visible flicker for uploaded photo avatars, since those are
// never cached by the service worker. reuseOrCreateAvatarElement lets a
// caller keep handing back the same node across renders when the avatar
// itself hasn't actually changed.
// Фото берём из кеша: клон уже загруженной картинки показывается сразу, без
// пустого мигания, даже если список вокруг пересобрали.
const photoProto = new Map();

function photoElement(player) {
  const src = `/uploads/${player.avatarValue}`;
  let proto = photoProto.get(src);
  if (!proto) {
    proto = document.createElement("img");
    proto.className = "avatar-img";
    proto.decoding = "sync";
    proto.src = src;
    photoProto.set(src, proto);
  }
  const img = proto.cloneNode(false);
  img.alt = player.name || "";
  return img;
}

// Строковая версия (avatarHtml) тоже прогревает кеш, чтобы повторный показ был мгновенным.
function warmPhoto(value) {
  const src = `/uploads/${value}`;
  if (photoProto.has(src) || typeof document === "undefined") return;
  const proto = document.createElement("img");
  proto.className = "avatar-img";
  proto.decoding = "sync";
  proto.src = src;
  photoProto.set(src, proto);
}

export function createAvatarElement(player) {
  if (player.avatarType === "photo") return photoElement(player);
  const { emoji, color } = parseAvatarValue(player.avatarValue);
  const span = document.createElement("span");
  span.className = "avatar-emoji";
  span.textContent = emoji;
  span.dataset.avatar = String(player.avatarValue);
  const c = safeColor(color);
  if (c) {
    span.classList.add("avatar-colored");
    span.style.background = c;
  }
  return span;
}

function avatarElementMatches(el, player) {
  if (!el) return false;
  if (player.avatarType === "photo") {
    return el.tagName === "IMG" && el.getAttribute("src") === `/uploads/${player.avatarValue}`;
  }
  return el.tagName === "SPAN" && el.dataset.avatar === String(player.avatarValue);
}

export function reuseOrCreateAvatarElement(existingEl, player) {
  return avatarElementMatches(existingEl, player) ? existingEl : createAvatarElement(player);
}
