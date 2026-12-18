import { authApi, hatApi } from "../../api.js";
import { confirmLeaveForCreate } from "../../activeGame.js";
import { saveSession, getDeviceId } from "../../storage.js";
import { navigate } from "../../router.js";
import { createAvatarPicker } from "../../avatarPicker.js";
import { mountWizardFrame } from "../../wizard.js";
import { escapeHtml } from "../../utils.js";

// The same three steps as the other games played from several phones: rules,
// who you are, then the room (its lobby is the third step).
const TOTAL_STEPS = 2;
const SLIDES = [
  {
    emoji: "✍️",
    title: "Напишите слова",
    text: "Каждый тайно пишет 5 слов: только существительные. Пока игра не началась, никто их не видит.",
    demo: { q: "Например", a: "чайник, море, Гагарин, зонт, лифт" },
  },
  {
    emoji: "🎩",
    title: "Всё в шляпу",
    text: "Слова смешиваются в общей шляпе, а игроки случайно делятся на команды по двое. Нечётный игрок усиливает одну из команд.",
  },
  {
    emoji: "⏱",
    title: "30 секунд на ход",
    text: "Загадывающий достаёт слово и объясняет его своей команде. Угадали: +1 очко и следующее слово. Слово не идёт? Верните его в шляпу за −1.",
  },
  {
    emoji: "🔁",
    title: "Три раунда",
    text: "Слова каждый раз те же. Сначала объясняйте словами, потом только жестами, а в конце одним словом. Нарушили правило: слово пропадает и минус очко.",
  },
];

export function renderHatHome(container) {
  // The setup always opens on the first step, however it was left last time.
  showRulesStep();

  function showRulesStep() {
    const body = mountWizardFrame(container, {
      current: 1,
      total: TOTAL_STEPS,
      title: "Правила",
      onBack: () => navigate("/"),
    });

    const track = document.createElement("div");
    track.className = "wz-slides";
    SLIDES.forEach((s) => {
      const slide = document.createElement("section");
      slide.className = "wz-slide";
      slide.innerHTML = `
        <div class="wz-slide-art" aria-hidden="true">${s.emoji}</div>
        <h2>${escapeHtml(s.title)}</h2>
        <p>${escapeHtml(s.text)}</p>
        ${
          s.demo
            ? `<div class="wz-demo"><span class="wz-demo-q">${escapeHtml(s.demo.q)}</span><span class="wz-demo-a"><em>${escapeHtml(s.demo.a)}</em></span></div>`
            : ""
        }
      `;
      track.appendChild(slide);
    });

    const dots = document.createElement("div");
    dots.className = "wz-dots";
    SLIDES.forEach(() => dots.appendChild(document.createElement("i")));

    let index = 0;
    function setIndex(i) {
      index = i;
      [...dots.children].forEach((d, n) => d.classList.toggle("on", n === i));
      next.textContent = i === SLIDES.length - 1 ? "Понятно, дальше" : "Дальше";
    }
    track.addEventListener("scroll", () => {
      const i = Math.round(track.scrollLeft / track.clientWidth);
      if (i !== index) setIndex(Math.max(0, Math.min(SLIDES.length - 1, i)));
    });

    const next = document.createElement("button");
    next.type = "button";
    next.className = "wz-cta";
    next.addEventListener("click", () => {
      if (index < SLIDES.length - 1) {
        const target = index + 1;
        setIndex(target);
        track.scrollTo({ left: track.clientWidth * target, behavior: "smooth" });
      } else {
        showWhoStep();
      }
    });

    const skip = document.createElement("button");
    skip.type = "button";
    skip.className = "wz-link";
    skip.textContent = "Пропустить правила";
    skip.addEventListener("click", showWhoStep);

    body.appendChild(track);
    body.appendChild(dots);
    body.appendChild(next);
    body.appendChild(skip);
    setIndex(0);
  }

  async function showWhoStep() {
    const body = mountWizardFrame(container, {
      current: 2,
      total: TOTAL_STEPS,
      title: "Кто вы",
      onBack: showRulesStep,
    });
    const form = document.createElement("div");
    form.className = "wz-form";
    body.appendChild(form);

    let profile = null;
    let authenticated = false;
    try {
      const session = await authApi.session();
      authenticated = Boolean(session.authenticated);
      if (session.authenticated && session.profileComplete) profile = session;
    } catch (e) {
      // not logged in or session check failed — fall back to a blank form
    }

    const nameLabel = document.createElement("label");
    nameLabel.className = "wz-field";
    nameLabel.innerHTML = `<span>Имя</span>`;
    const nameInput = document.createElement("input");
    nameInput.className = "text-input";
    nameInput.placeholder = "Как вас зовут?";
    nameInput.maxLength = 20;
    nameInput.autocomplete = "nickname";
    if (profile) nameInput.value = profile.name;
    nameLabel.appendChild(nameInput);

    const avatarField = document.createElement("div");
    avatarField.className = "wz-field";
    avatarField.innerHTML = `<span>Аватар</span>`;
    const picker = createAvatarPicker(
      profile ? { avatarType: profile.avatarType, avatarValue: profile.avatarValue } : undefined
    );
    avatarField.appendChild(picker.element);

    const errorEl = document.createElement("div");
    errorEl.className = "error-msg";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "wz-cta";
    btn.textContent = "Создать игру";
    btn.addEventListener("click", async () => {
      const name = nameInput.value.trim();
      if (!name) {
        errorEl.textContent = "Введите имя";
        nameInput.focus();
        return;
      }
      if (picker.isUploading()) {
        errorEl.textContent = "Дождитесь загрузки фото";
        return;
      }
      btn.disabled = true;
      errorEl.textContent = "";
      try {
        const avatar = picker.getValue();
        if (!(await confirmLeaveForCreate("Шляпа"))) {
          btn.disabled = false;
          return;
        }
        const res = await hatApi.createRoom({ name, ...avatar, deviceId: getDeviceId() });
        saveSession(res.code, { token: res.token, playerId: res.playerId });
        navigate(`/hat/r/${res.code}`);
      } catch (e) {
        errorEl.textContent = e.message;
        btn.disabled = false;
      }
    });

    form.appendChild(nameLabel);
    form.appendChild(avatarField);
    form.appendChild(errorEl);
    form.appendChild(btn);

    const need = document.createElement("p");
    need.className = "wz-note";
    need.textContent = "Играют с разных телефонов, от 4 до 12 человек.";
    form.appendChild(need);

    if (!authenticated) {
      const note = document.createElement("p");
      note.className = "wz-note";
      note.innerHTML = `<a href="/account">Войдите в аккаунт</a>, и имя с аватаркой подставятся сами`;
      note.querySelector("a").addEventListener("click", (e) => {
        e.preventDefault();
        navigate("/account");
      });
      form.appendChild(note);
    }
  }
}
