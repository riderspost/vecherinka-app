import { authApi, mirageApi } from "../../api.js";
import { mountWizardFrame } from "../../wizard.js";
import { navigate } from "../../router.js";
import { escapeHtml } from "../../utils.js";
import { createImageCropper } from "../../imageCropper.js";

// "Предложить картинку для Миражей": pick a photo from the gallery, choose the
// 5:7 part of it, check the list, send. The picture then waits in the admin's
// «на проверке» queue.
//
// It is reached two ways: from the idea wizard (its first screen, "what are you
// suggesting", is step 1 and `onBackToType` goes back to it) and from the
// Миражи page (no such screen, so the wizard is one step shorter).
//
// `onExit(notice?)` is called when the wizard is left: back from the first
// screen, or after sending (with a thank-you line).

const CHECKS = [
  "Нет текста на картинке",
  "Нет узнаваемых лиц",
  "Не 18+, фото моё или без авторских прав",
];

const TITLES = { crop: "Картинка", review: "Проверьте" };

export function openMirageImageWizard(container, { onExit, onBackToType }) {
  const lead = onBackToType ? 1 : 0; // screens that came before this wizard's own
  const steps = ["crop", "review"];
  const total = steps.length + lead;
  const cropper = createImageCropper();
  const state = { blob: null, previewUrl: null, checks: CHECKS.map(() => false) };
  let current = "crop";
  let allowed = null; // null: not asked yet

  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  input.hidden = true;

  function leave(notice) {
    cropper.destroy();
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    onExit(notice);
  }

  function go(id) {
    current = id;
    draw();
  }

  function draw() {
    const index = steps.indexOf(current);
    const body = mountWizardFrame(container, {
      current: index + 1 + lead,
      total,
      title: TITLES[current],
      onBack: () => {
        if (index > 0) return go(steps[index - 1]);
        if (onBackToType) {
          cropper.destroy();
          return onBackToType();
        }
        leave();
      },
    });
    if (allowed === false) return drawGate(body);
    STEP[current](body);
  }

  function question(body, title, note) {
    const q = document.createElement("div");
    q.className = "idea-q";
    q.innerHTML = `<h2>${escapeHtml(title)}</h2>${note ? `<p>${escapeHtml(note)}</p>` : ""}`;
    body.appendChild(q);
  }

  function button(body, label, className, onClick) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = className;
    btn.textContent = label;
    btn.addEventListener("click", onClick);
    body.appendChild(btn);
    return btn;
  }

  function errorLine(body) {
    const el = document.createElement("div");
    el.className = "error-msg";
    body.appendChild(el);
    return el;
  }

  // Suggesting needs an account, so the author can see what became of the picture.
  function drawGate(body) {
    const gate = document.createElement("div");
    gate.className = "hub-gate";
    gate.innerHTML = `
      <span class="hub-gate-emoji" aria-hidden="true">🌀</span>
      <b>Предложите свою картинку</b>
      <p>Предлагать можно после входа в аккаунт: так вы увидите, что стало с вашей картинкой.</p>
    `;
    button(gate, "Войти", "hub-login-btn", () => navigate("/account"));
    body.appendChild(gate);
  }

  const STEP = {
    crop(body) {
      question(
        body,
        cropper.hasImage() ? "Выберите часть фото" : "Выберите фото",
        cropper.hasImage()
          ? "В игре карточка будет вертикальной, 5:7. Выберите, что в неё попадёт."
          : "Странная многозначная картинка, к которой можно придумать ассоциацию. Фото берём из галереи."
      );
      const err = errorLine(body);

      async function pick(file) {
        err.textContent = "";
        try {
          await cropper.load(file);
          state.blob = null;
          draw();
        } catch (e) {
          err.textContent = e.message;
        }
      }
      input.onchange = () => {
        const file = input.files && input.files[0];
        input.value = "";
        if (file) pick(file);
      };
      body.appendChild(input);

      if (!cropper.hasImage()) {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "mood-card";
        card.innerHTML = `
          <span class="mood-emoji" style="background:rgba(138, 92, 255, 0.2)" aria-hidden="true">🖼</span>
          <span class="mood-text"><b>Выбрать из галереи</b><small>JPG, PNG или WebP</small></span>
        `;
        card.addEventListener("click", () => input.click());
        body.insertBefore(card, err);
        return;
      }

      body.insertBefore(cropper.element, err);
      button(body, "🖼 Выбрать другое фото", "wz-link", () => input.click());
      const next = button(body, "Дальше", "wz-cta", async () => {
        next.disabled = true;
        err.textContent = "";
        try {
          state.blob = await cropper.getBlob();
          if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
          state.previewUrl = URL.createObjectURL(state.blob);
          go("review");
        } catch (e) {
          err.textContent = e.message;
          next.disabled = false;
        }
      });
    },

    review(body) {
      question(body, "Всё верно?", "Так картинку увидит администратор.");

      const prev = document.createElement("div");
      prev.className = "idea-preview";
      prev.innerHTML = `
        <div class="idea-preview-who">Картинка для Миражей</div>
        <div class="crop-final"><img src="${state.previewUrl}" alt="Ваша картинка" /></div>
      `;
      body.appendChild(prev);

      const list = document.createElement("div");
      list.className = "crop-checks";
      const err = errorLine(body);
      const send = button(body, "Отправить на проверку", "wz-cta", submit);
      const sync = () => (send.disabled = !state.checks.every(Boolean));
      CHECKS.forEach((label, i) => {
        const row = document.createElement("label");
        row.className = "crop-check";
        row.innerHTML = `<input type="checkbox" /><span>${escapeHtml(label)}</span>`;
        const box = row.querySelector("input");
        box.checked = state.checks[i];
        box.addEventListener("change", () => {
          state.checks[i] = box.checked;
          sync();
        });
        list.appendChild(row);
      });
      body.insertBefore(list, err);
      sync();

      async function submit() {
        send.disabled = true;
        err.textContent = "";
        try {
          await mirageApi.submitCard(state.blob);
          leave("Спасибо! Картинка отправлена на проверку.");
        } catch (e) {
          err.textContent = e.message;
          sync();
        }
      }
    },
  };

  draw();
  authApi
    .session()
    .then((session) => {
      allowed = Boolean(session.authenticated);
      if (!allowed) draw();
    })
    .catch(() => {
      // the server checks again when the picture is sent
    });
}
