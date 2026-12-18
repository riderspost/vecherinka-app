import { api } from "../../api.js";
import { navigate } from "../../router.js";
import { GAMES } from "../../games.js";
import { openBottomSheet } from "../../swipeSheet.js";

// Вход по коду открыт всем, с аккаунтом и без. Код принадлежит одной игре, а страница игры
// сама спросит у новичка имя и аватар, поэтому здесь только находим игру и передаём дальше.
// Если игрок уже в другой игре, шторку «Войти в другую игру?» покажет main.js.

const CODE_LEN = 5; // буквы и цифры, ввод с обычной клавиатуры

async function findGame(code) {
  const info = await api.getTakenEmojis(code);
  const game = GAMES.find((g) => g.id === info.gameType);
  if (!game) throw new Error("Не удалось определить игру по этому коду");
  if (info.status === "finished" || info.status === "final_results") throw new Error("Эта игра уже завершена");
  if (info.deviceMode === "local") {
    throw new Error("В этой игре играют с одного телефона: попросите ведущего добавить вас");
  }
  return game;
}

// Шторка с кодом: ячейки и ввод с обычной клавиатуры; вход сам после пятого символа.
function openJoinSheet() {
  openBottomSheet({
    title: "Введите код игры",
    build: (content, close) => {
      content.innerHTML = `
        <p class="gm-sheet-text join-sub">Код назвал ведущий игры</p>
        <label class="join-cells" aria-label="Код игры">
          ${'<span class="join-cell"></span>'.repeat(CODE_LEN)}
          <input class="join-input" inputmode="text" autocomplete="off" autocapitalize="characters"
                 spellcheck="false" maxlength="${CODE_LEN}" aria-label="Код игры" />
        </label>
        <div class="error-msg join-error" role="alert"></div>
        <div class="gm-sheet-buttons"><button type="button" class="gm-btn primary join-go" disabled>Присоединиться</button></div>`;
      const input = content.querySelector(".join-input");
      const cells = [...content.querySelectorAll(".join-cell")];
      const err = content.querySelector(".join-error");
      const go = content.querySelector(".join-go");
      function draw() {
        cells.forEach((c, i) => {
          c.textContent = input.value[i] || "";
          c.classList.toggle("on", i === Math.min(input.value.length, CODE_LEN - 1));
        });
        go.disabled = input.value.length !== CODE_LEN;
      }
      async function submit() {
        const code = input.value.trim().toUpperCase();
        if (code.length !== CODE_LEN) return;
        go.disabled = true;
        err.textContent = "";
        try {
          const game = await findGame(code);
          close();
          navigate(game.roomPath(code));
        } catch (e) {
          err.textContent = e.message;
          go.disabled = false;
        }
      }
      input.addEventListener("input", () => {
        input.value = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
        err.textContent = "";
        draw();
        if (input.value.length === CODE_LEN) submit();
      });
      input.addEventListener("keydown", (e) => e.key === "Enter" && submit());
      go.addEventListener("click", submit);
      draw();
      setTimeout(() => input.focus(), 50);
    },
  });
}

// Строка над заголовком «Игры»: «Есть код игры?» и кнопка «Ввести код», которая выдвигает панель.
export function joinByCodeForm() {
  const row = document.createElement("div");
  row.className = "join-line";
  row.innerHTML = `<span class="join-line-label">Есть код игры?</span><button type="button" class="join-line-go">Ввести код</button>`;
  row.querySelector("button").addEventListener("click", openJoinSheet);
  return row;
}
