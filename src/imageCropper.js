// A picker for "which part of the photo to keep": the photo stands still, a
// frame of a fixed shape (5:7 by default) is moved over it and resized.
// Written to be used wherever a player has to cut a photo to a shape, the
// pictures for «Миражи» now and avatars later (aspect: 1).
//
//   const cropper = createImageCropper({ aspect: 5 / 7, outWidth: 750, outHeight: 1050 });
//   container.appendChild(cropper.element);
//   await cropper.load(file);            // rejects when the file is not a picture
//   const blob = await cropper.getBlob(); // JPEG of exactly outWidth x outHeight
//
// The frame is moved by dragging it (or with the arrow keys), resized by the
// corner handle, the slider, the mouse wheel or the + / - keys.

const MIN_FRAME_SHARE = 0.2; // the smallest frame is a fifth of the biggest one
const DEFAULT_MAX_STAGE_HEIGHT = 320;
const FALLBACK_STAGE_WIDTH = 308;

export function createImageCropper({
  aspect = 5 / 7,
  outWidth = 750,
  outHeight = 1050,
  maxStageHeight = DEFAULT_MAX_STAGE_HEIGHT,
  shape = "rect", // "circle": the frame and the preview are round (avatars)
  previewWidth = 70,
  previewLabel = "Так будет в игре:",
  hint = "Двигайте прямоугольник по фото и меняйте его размер, как рамку аватарки.",
} = {}) {
  const root = document.createElement("div");
  root.className = "crop";
  if (shape === "circle") root.classList.add("crop--circle");
  root.innerHTML = `
    <div class="crop-stage-wrap"><div class="crop-stage" hidden>
      <img class="crop-img" alt="" draggable="false" />
      <div class="crop-frame" tabindex="0" role="group" aria-label="Рамка: двигайте, чтобы выбрать часть фото">
        <span class="crop-handle" aria-hidden="true"></span>
      </div>
    </div></div>
    <p class="crop-hint"></p>
    <label class="crop-zoom">
      <span>Размер рамки</span>
      <input type="range" min="0" max="100" step="1" value="100" />
    </label>
    <div class="crop-preview-row">
      <span class="crop-preview-label"></span>
      <canvas class="crop-preview" aria-label="Так карточка будет выглядеть в игре"></canvas>
    </div>
  `;
  const stage = root.querySelector(".crop-stage");
  const img = root.querySelector(".crop-img");
  const frame = root.querySelector(".crop-frame");
  const handle = root.querySelector(".crop-handle");
  const slider = root.querySelector(".crop-zoom input");
  const preview = root.querySelector(".crop-preview");
  root.querySelector(".crop-hint").textContent = hint;
  root.querySelector(".crop-preview-label").textContent = previewLabel;
  preview.width = Math.round(previewWidth * 2); // sharp on phones
  preview.height = Math.round((previewWidth / aspect) * 2);
  preview.style.width = `${previewWidth}px`;
  preview.style.height = `${Math.round(previewWidth / aspect)}px`;
  root.classList.add("is-empty");

  let url = null;
  let ready = false;
  // sizes of the photo as drawn on the screen, and the frame inside it (screen pixels)
  let dw = 0;
  let dh = 0;
  let scale = 1;
  const box = { x: 0, y: 0, w: 0 };
  let raf = 0;

  const frameH = (w = box.w) => w / aspect;
  const maxW = () => Math.min(dw, dh * aspect);
  const minW = () => Math.max(24, maxW() * MIN_FRAME_SHARE);

  function clampBox() {
    box.w = Math.min(Math.max(box.w, minW()), maxW());
    box.x = Math.min(Math.max(box.x, 0), dw - box.w);
    box.y = Math.min(Math.max(box.y, 0), dh - frameH());
  }

  function paint() {
    frame.style.left = `${box.x}px`;
    frame.style.top = `${box.y}px`;
    frame.style.width = `${box.w}px`;
    frame.style.height = `${frameH()}px`;
    const span = maxW() - minW();
    slider.value = String(span > 0 ? Math.round(((box.w - minW()) / span) * 100) : 100);
    if (!raf) raf = requestAnimationFrame(() => ((raf = 0), drawPreview()));
  }

  // source rectangle, in pixels of the original photo
  function sourceRect() {
    return { sx: box.x / scale, sy: box.y / scale, sw: box.w / scale, sh: frameH() / scale };
  }

  function draw(canvas) {
    const ctx = canvas.getContext("2d");
    const { sx, sy, sw, sh } = sourceRect();
    ctx.fillStyle = "#fff"; // a transparent PNG gets a white background
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
  }

  function drawPreview() {
    if (ready) draw(preview);
  }

  function layout() {
    if (!ready) return;
    const available = stage.parentElement.clientWidth || FALLBACK_STAGE_WIDTH;
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    const oldScale = scale;
    const share = dw ? { x: box.x / dw, y: box.y / dh, w: box.w / dw } : null;
    scale = Math.min(available / nw, maxStageHeight / nh);
    dw = nw * scale;
    dh = nh * scale;
    stage.style.width = `${dw}px`;
    stage.style.height = `${dh}px`;
    if (share && oldScale) {
      // the screen got wider or narrower: keep the frame on the same part of the photo
      box.x = share.x * dw;
      box.y = share.y * dh;
      box.w = share.w * dw;
    } else {
      box.w = maxW();
      box.x = (dw - box.w) / 2;
      box.y = (dh - frameH()) / 2;
    }
    clampBox();
    paint();
  }

  // ---- moving and resizing ----

  function drag(el, onMove) {
    let start = null;
    el.addEventListener("pointerdown", (e) => {
      if (!ready || (e.pointerType === "mouse" && e.button !== 0)) return;
      e.preventDefault();
      e.stopPropagation();
      el.setPointerCapture(e.pointerId);
      start = { px: e.clientX, py: e.clientY, x: box.x, y: box.y, w: box.w };
      frame.classList.add("is-dragging");
    });
    el.addEventListener("pointermove", (e) => {
      if (!start) return;
      onMove(e.clientX - start.px, e.clientY - start.py, start);
      clampBox();
      paint();
    });
    const stop = () => {
      start = null;
      frame.classList.remove("is-dragging");
    };
    el.addEventListener("pointerup", stop);
    el.addEventListener("pointercancel", stop);
  }

  drag(frame, (dx, dy, s) => {
    box.x = s.x + dx;
    box.y = s.y + dy;
  });
  drag(handle, (dx, dy, s) => {
    // the corner follows the finger: the top-left corner stays where it was
    const w = Math.max(s.w + dx, s.w + dy * aspect);
    box.w = Math.min(w, dw - s.x, (dh - s.y) * aspect);
    box.x = s.x;
    box.y = s.y;
  });

  // resize around the middle of the frame
  function zoomTo(w) {
    const cx = box.x + box.w / 2;
    const cy = box.y + frameH() / 2;
    box.w = Math.min(Math.max(w, minW()), maxW());
    box.x = cx - box.w / 2;
    box.y = cy - frameH() / 2;
    clampBox();
    paint();
  }

  slider.addEventListener("input", () => zoomTo(minW() + ((maxW() - minW()) * Number(slider.value)) / 100));
  stage.addEventListener(
    "wheel",
    (e) => {
      if (!ready) return;
      e.preventDefault();
      zoomTo(box.w * (e.deltaY > 0 ? 1.06 : 0.94));
    },
    { passive: false }
  );
  frame.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 20 : 5;
    const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (moves[e.key]) {
      box.x += moves[e.key][0];
      box.y += moves[e.key][1];
      clampBox();
      paint();
    } else if (e.key === "+" || e.key === "=") {
      zoomTo(box.w * 1.08);
    } else if (e.key === "-") {
      zoomTo(box.w * 0.92);
    } else {
      return;
    }
    e.preventDefault();
  });

  if (typeof ResizeObserver === "function") new ResizeObserver(layout).observe(root);

  // ---- public ----

  function release() {
    if (url) URL.revokeObjectURL(url);
    url = null;
  }

  return {
    element: root,

    // Shows a photo. Rejects (with a message to show) when it cannot be opened.
    load(file) {
      release();
      ready = false;
      dw = 0;
      dh = 0;
      scale = 1;
      url = URL.createObjectURL(file);
      return new Promise((resolve, reject) => {
        img.onload = () => {
          if (!img.naturalWidth || !img.naturalHeight) return fail();
          ready = true;
          root.classList.remove("is-empty");
          stage.hidden = false;
          layout();
          resolve();
        };
        img.onerror = fail;
        function fail() {
          release();
          ready = false;
          stage.hidden = true;
          root.classList.add("is-empty");
          reject(new Error("Не удалось открыть фото. Выберите другое, лучше JPG или PNG"));
        }
        img.src = url;
      });
    },

    hasImage: () => ready,

    // The chosen part of the photo as a JPEG of exactly outWidth x outHeight.
    getBlob(type = "image/jpeg", quality = 0.9) {
      return new Promise((resolve, reject) => {
        if (!ready) return reject(new Error("Сначала выберите фото"));
        const canvas = document.createElement("canvas");
        canvas.width = outWidth;
        canvas.height = outHeight;
        draw(canvas);
        canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("Не удалось подготовить картинку"))), type, quality);
      });
    },

    destroy() {
      release();
      if (raf) cancelAnimationFrame(raf);
      root.remove();
    },
  };
}
