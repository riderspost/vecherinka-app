// Настройки → Приватность: кто может звать меня в игру и список заблокированных.

import { navigate } from "../router.js";
import { onlineApi } from "../api.js";
import { createAvatarElement } from "../avatarPicker.js";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const POLICIES = [
  { value: "friends", label: "Друзья" },
  { value: "nobody", label: "Никто" },
];

export function renderPrivacyTab(shell) {
  const { body } = shell;
  body.classList.add("settings-body");
  const head = el("div", "on-back-row");
  const back = el("button", "on-back", "‹");
  back.type = "button";
  back.setAttribute("aria-label", "Назад в настройки");
  back.addEventListener("click", () => navigate("/settings"));
  head.append(back, el("h2", "hub-h", "Приватность"));
  body.appendChild(head);

  const holder = el("div", "on-holder");
  body.appendChild(holder);

  shell.sessionPromise.then((session) => {
    if (!body.isConnected) return;
    if (!session.authenticated) {
      holder.appendChild(el("div", "hist-empty", "Настройки приватности появятся после входа в аккаунт."));
      return;
    }
    draw(holder);
  });
}

async function draw(holder) {
  let policy = "friends";
  let blocks = [];
  try {
    [policy, blocks] = await Promise.all([
      onlineApi.privacy().then((r) => r.invitePolicy),
      onlineApi.blocks().then((r) => r.blocks),
    ]);
  } catch (e) {
    holder.appendChild(el("div", "hist-empty", e.message));
    return;
  }

  const pol = el("section", "on-section");
  pol.appendChild(el("h3", "on-h", "Кто может звать меня в игру"));
  const seg = el("div", "on-seg");
  POLICIES.forEach((p) => {
    const b = el("button", "on-seg-btn", p.label);
    b.type = "button";
    b.setAttribute("aria-pressed", String(p.value === policy));
    b.addEventListener("click", async () => {
      try {
        await onlineApi.setPrivacy(p.value);
        policy = p.value;
        seg.querySelectorAll(".on-seg-btn").forEach((x, i) => x.setAttribute("aria-pressed", String(POLICIES[i].value === policy)));
      } catch (e) {
        alert(e.message);
      }
    });
    seg.appendChild(b);
  });
  pol.appendChild(seg);
  pol.appendChild(el("p", "wz-note", "Приглашения приходят только от друзей. «Никто» закрывает и их. Зайти в игру по коду или из списка можно в любом случае."));
  holder.appendChild(pol);

  const bl = el("section", "on-section");
  const title = el("h3", "on-h", `Заблокированные · ${blocks.length}`);
  bl.appendChild(title);
  const list = el("div", "on-blocks");
  const empty = el("p", "wz-note", "Никого нет. Заблокировать можно из карточки игрока в лобби или в итогах.");
  function paintEmpty() {
    title.textContent = `Заблокированные · ${list.children.length}`;
    empty.hidden = list.children.length > 0;
  }
  blocks.forEach((b) => {
    const row = el("div", "on-block");
    const av = el("span", "on-block-av");
    av.appendChild(createAvatarElement({ avatarType: b.avatarType, avatarValue: b.avatarValue, name: b.name }));
    const un = el("button", "on-unblock", "Разблокировать");
    un.type = "button";
    un.addEventListener("click", async () => {
      un.disabled = true;
      try {
        await onlineApi.unblock(b.id);
        row.remove();
        paintEmpty();
      } catch (e) {
        alert(e.message);
        un.disabled = false;
      }
    });
    row.append(av, el("b", "", b.name), un);
    list.appendChild(row);
  });
  bl.append(list, empty);
  paintEmpty();
  holder.appendChild(bl);
}
