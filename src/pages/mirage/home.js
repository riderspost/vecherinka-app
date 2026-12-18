import { visibilityPicker } from "../../onlineUi.js";
import { authApi, mirageApi } from "../../api.js";
import { confirmLeaveForCreate } from "../../activeGame.js";
import { saveSession, getDeviceId } from "../../storage.js";
import { navigate } from "../../router.js";
import { createAvatarPicker } from "../../avatarPicker.js";
import { mountWizardFrame } from "../../wizard.js";
import { escapeHtml } from "../../utils.js";

// Four steps: rules, who you are, where you sit (together or apart), then the
// room (its lobby with the invitation is the fourth step).
const TOTAL_STEPS = 3;
const SLIDES = [
  {
    emoji: "🃏",
    title: "У каждого пять карт",
    text: "Картинки странные и многозначные. Свои карты видите только вы.",
  },
  {
    emoji: "💭",
    title: "Загадайте ассоциацию",
    text: "Тот, чей ход, тайно выбирает карту и даёт к ней ассоциацию: фразу или голосом. Её должны угадать не все, но хоть кто-то.",
    demo: { q: "Например", a: "«Сон, из которого не хочется вылезать»" },
  },
  {
    emoji: "🕵️",
    title: "Подложите похожие",
    text: "Остальные выбирают из своих карт самую подходящую. Все карты перемешиваются и открываются на столе.",
  },
  {
    emoji: "🗳️",
    title: "Угадайте загаданную",
    text: "Голосуйте за карту, которую загадали. Загадывающему 3 очка, если угадали не все. Вам очко за верную карту и очко за каждый голос за вашу. Первый до 30 очков побеждает.",
  },
];

// `notice`: a line to show once on the first step (a thank-you after a suggested picture)
export function renderMirageHome(container, notice) {
  // What was typed on step 2 survives a trip back from step 3.
  const draft = { name: "", avatar: null, oneRoom: false };
  // The setup always opens on the first step, however it was left last time.
  showRulesStep(notice);

  function showRulesStep(notice) {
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
        showModeStep();
      }
    });

    const skip = document.createElement("button");
    skip.type = "button";
    skip.className = "wz-link";
    skip.textContent = "Пропустить правила";
    skip.addEventListener("click", showModeStep);

    if (notice) {
      const note = document.createElement("div");
      note.className = "wz-success";
      note.textContent = notice;
      body.appendChild(note);
    }
    body.appendChild(track);
    body.appendChild(dots);
    body.appendChild(next);
    body.appendChild(skip);

    setIndex(0);
  }

  async function showWhoStep() {
    const body = mountWizardFrame(container, {
      current: 3,
      total: TOTAL_STEPS,
      title: "Кто вы",
      onBack: showModeStep,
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
    if (draft.name) nameInput.value = draft.name;
    else if (profile) nameInput.value = profile.name;
    nameLabel.appendChild(nameInput);

    const avatarField = document.createElement("div");
    avatarField.className = "wz-field";
    avatarField.innerHTML = `<span>Аватар</span>`;
    const picker = createAvatarPicker(
      draft.avatar
        ? { avatarType: draft.avatar.avatarType, avatarValue: draft.avatar.avatarValue }
        : profile
          ? { avatarType: profile.avatarType, avatarValue: profile.avatarValue }
          : undefined
    );
    avatarField.appendChild(picker.element);

    // «Кто может зайти»: по коду, только друзья или открытая (из вкладки «Онлайн» открывается сразу «открытая»)
    const vis = visibilityPicker({ authenticated, initial: new URLSearchParams(window.location.search).get("open") ? "open" : "code" });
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
        if (!(await confirmLeaveForCreate("Миражи"))) {
          btn.disabled = false;
          return;
        }
        const res = await mirageApi.createRoom({
          name,
          ...picker.getValue(),
          oneRoom: draft.oneRoom,
          visibility: vis.getValue(),
          deviceId: getDeviceId(),
          deviceId: getDeviceId(),
        });
        saveSession(res.code, { token: res.token, playerId: res.playerId });
        navigate(`/mirage/r/${res.code}`);
      } catch (e) {
        errorEl.textContent = e.message;
        btn.disabled = false;
      }
    });

    form.appendChild(nameLabel);
    form.appendChild(avatarField);
    if (!draft.oneRoom) form.appendChild(vis.element);
    form.appendChild(errorEl);
    form.appendChild(btn);

    const need = document.createElement("p");
    need.className = "wz-note";
    need.textContent = "У каждого свой телефон, от 3 человек.";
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
  // Step 3: how the players sit. It decides how the association is given and
  // can still be changed in the lobby, before the start.
  function showModeStep() {
    const body = mountWizardFrame(container, {
      current: 2,
      total: TOTAL_STEPS,
      title: "Как играем",
      onBack: showRulesStep,
    });
    const form = document.createElement("div");
    form.className = "wz-form";
    body.appendChild(form);

    const seg = document.createElement("div");
    seg.className = "mm-seg";
    form.appendChild(seg);
    const hint = document.createElement("p");
    hint.className = "mm-hint";
    form.appendChild(hint);
    const modes = [
      { icon: "🌐", name: "На расстоянии", text: "Каждый у себя: пишем ассоциацию или записываем голосом." },
      { icon: "🗣", name: "Сидим рядом", text: "Говорим ассоциацию вслух, писать не нужно." },
    ];
    function paint() {
      seg.innerHTML = "";
      modes.forEach((m, i) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = Number(draft.oneRoom) === i ? "on" : "";
        b.textContent = `${m.icon} ${m.name}`;
        b.addEventListener("click", () => {
          draft.oneRoom = Boolean(i);
          paint();
        });
        seg.appendChild(b);
      });
      hint.textContent = modes[Number(draft.oneRoom)].text;
    }
    paint();

    const note = document.createElement("p");
    note.className = "wz-note";
    note.textContent = "Свой телефон нужен каждому в обоих режимах. Режим можно поменять на экране приглашения.";
    form.appendChild(note);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "wz-cta";
    btn.textContent = "Дальше";
    btn.addEventListener("click", showWhoStep);
    form.appendChild(btn);
  }
}
