import { navigate } from "../router.js";
import { mountWizardFrame } from "../wizard.js";

// «Правила и условия». Текст-заглушка: окончательную редакцию пишет юрист.
export function renderTermsPage(container) {
  const body = mountWizardFrame(container, {
    current: 1,
    total: 0,
    title: "Правила и условия",
    onBack: () => (window.history.length > 1 ? window.history.back() : navigate("/")),
  });
  body.classList.add("settings-body");
  const text = document.createElement("div");
  text.className = "terms-text";
  text.innerHTML = `
    <p><b>Здесь будет текст Правил и условий.</b> Сейчас это заглушка: окончательную редакцию подготовит юрист.</p>
    <p>Что войдёт в документ: правила пользования приложением, правила программы монет (монеты это внутреннее поощрение за одобренные идеи, их нельзя продать, вывести или передать), условия, на которых вы даёте право использовать предложенные вами идеи в играх.</p>
  `;
  body.appendChild(text);
}
