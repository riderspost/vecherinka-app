import { isSignedIn } from "../../api.js";
import { detectPlatform, isRunningStandalone } from "../../pwaInstall.js";
import { openInstallSheet } from "../../installSheet.js";
import { navigate } from "../../router.js";
import { decidePushState } from "../../pushState.js";
import { disablePush, enablePush, pushPermission, pushServerEnabled, pushSubscribed, pushSupported } from "../../pushClient.js";

// Строка «Уведомления» во вкладке «Настройки»: переключатель пушей для этого телефона.
// Состояния описывает src/pushState.js; здесь только собираем факты и рисуем.
export function pushRow() {
  const row = document.createElement("div");
  row.className = "hub-row hub-row-push";
  let busy = false;
  let note = "";

  async function draw() {
    const facts = {
      signedIn: isSignedIn(),
      supported: pushSupported(),
      ios: detectPlatform() === "ios",
      standalone: isRunningStandalone(),
      permission: pushPermission(),
      serverEnabled: true,
      subscribed: false,
    };
    if (facts.signedIn && facts.supported && facts.permission !== "denied") {
      [facts.serverEnabled, facts.subscribed] = await Promise.all([pushServerEnabled(), pushSubscribed()]);
    }
    if (!row.isConnected && row.dataset.drawn) return;
    row.dataset.drawn = "1";
    const st = decidePushState(facts);
    const on = st.kind === "on";
    const toggleable = st.action === "enable" || st.action === "disable";
    row.innerHTML = "";
    row.classList.toggle("hub-row-done", on);

    const icon = document.createElement("span");
    icon.className = "hub-row-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = on ? "🔔" : "🔕";
    const text = document.createElement("span");
    text.className = "hub-row-text";
    text.append("Уведомления");
    const small = document.createElement("small");
    small.textContent = note || st.hint;
    text.appendChild(small);
    row.append(icon, text);

    if (toggleable) {
      const sw = document.createElement("button");
      sw.type = "button";
      sw.className = "push-switch" + (on ? " on" : "");
      sw.setAttribute("role", "switch");
      sw.setAttribute("aria-checked", on ? "true" : "false");
      sw.setAttribute("aria-label", "Уведомления");
      sw.disabled = busy;
      sw.appendChild(document.createElement("i"));
      sw.addEventListener("click", () => act(st.action));
      row.appendChild(sw);
    } else if (st.action) {
      const go = document.createElement("button");
      go.type = "button";
      go.className = "push-link";
      go.textContent = st.action === "login" ? "Войти" : "Как";
      go.addEventListener("click", () => act(st.action));
      row.appendChild(go);
    }
  }

  async function act(action) {
    if (busy) return;
    if (action === "login") return navigate("/account");
    if (action === "install") return openInstallSheet();
    busy = true;
    note = "";
    await draw();
    try {
      if (action === "enable") {
        const result = await enablePush();
        if (result === "error") note = "Не получилось. Попробуйте ещё раз позже";
        else if (result === "default") note = "Разрешение не выдано: уведомления остались выключены";
      } else {
        await disablePush();
      }
    } finally {
      busy = false;
      await draw();
    }
  }

  draw();
  return row;
}
