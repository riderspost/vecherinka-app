import { openBottomSheet } from "../../swipeSheet.js";
import { createShareBlock } from "../../shareBlock.js";
import { friendsApi } from "../../api.js";

const INVITE_TEXT = "Давай играть в PLYNGER, добавляйся ко мне в друзья:";

// Шторка «Позвать в PLYNGER»: личный QR и постоянная ссылка. Человек, который зарегистрируется
// по ссылке, получит запрос в друзья (или сразу станет другом, если так включено в админке).
export function openInviteSheet() {
  openBottomSheet({
    title: "Позвать в PLYNGER",
    build: (content) => {
      content.classList.add("fr-invite-sheet");
      const note = document.createElement("p");
      note.className = "share3-note";
      note.textContent = "Человек зарегистрируется по вашей ссылке и получит запрос в друзья. Ссылка личная и постоянная.";
      content.appendChild(note);

      const qr = document.createElement("div");
      qr.className = "fr-qr";
      qr.textContent = "…";
      content.appendChild(qr);

      const rest = document.createElement("div");
      content.appendChild(rest);

      friendsApi
        .invite()
        .then((invite) => {
          // QR отдаёт сервер картинкой: тот же адрес, что в ссылке
          qr.textContent = "";
          const img = document.createElement("img");
          img.src = `/api/friends/invite-qr.svg?c=${encodeURIComponent(invite.code)}`;
          img.alt = "QR-код вашей ссылки";
          img.width = 200;
          img.height = 200;
          img.addEventListener("error", () => {
            qr.textContent = "";
            qr.classList.add("fr-qr-off");
          });
          qr.appendChild(img);
          rest.appendChild(createShareBlock({ url: invite.url, text: INVITE_TEXT }));
        })
        .catch(() => {
          qr.textContent = "";
          const err = document.createElement("p");
          err.className = "share3-note";
          err.textContent = "Не получилось получить ссылку. Проверьте интернет и попробуйте ещё раз.";
          rest.appendChild(err);
        });
    },
  });
}
