// Логика шага «Как играем» без экрана: что выбрано по умолчанию и какая
// видимость уйдёт на сервер. Отдельно, чтобы проверять тестами.

export const ACCESS = [
  { value: "code", icon: "🔒", title: "Закрытая игра", note: "Зайти можно только по коду, ссылке или QR. Друзей из приложения можно позвать вручную.", needsAccount: false },
  { value: "friends", icon: "👥", title: "Открытая для друзей", note: "Друзья увидят игру во вкладке «Онлайн» и зайдут сами. Остальных можно позвать по ссылке.", needsAccount: true },
  { value: "open", icon: "🌍", title: "Открытая для всех", note: "Игру увидят все в приложении и смогут зайти сами. Друзей и других людей можно позвать по ссылке.", needsAccount: true },
];

// fromOnline: человек пришёл из вкладки «Онлайн» (?open=1).
export function defaultChoice({ fromOnline, authenticated }) {
  if (!fromOnline) return { together: true, access: "code" };
  return { together: false, access: authenticated ? "open" : "code" };
}

// Значение видимости для сервера. «Сидим рядом» — всегда по коду;
// гостю недоступно ничего, кроме «Закрытой игры».
export function resolveVisibility({ together, access, authenticated }) {
  if (together || !authenticated) return "code";
  return ACCESS.some((o) => o.value === access) ? access : "code";
}

export function isLocked(option, authenticated) {
  return Boolean(option.needsAccount && !authenticated);
}
