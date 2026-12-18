// Логика шага «Как играем» без экрана: что выбрано по умолчанию и какая
// видимость уйдёт на сервер. Отдельно, чтобы проверять тестами.

export const ACCESS = [
  { value: "code", icon: "🎟", title: "По приглашению", note: "Только по коду или ссылке. Друзей можно позвать вручную из лобби.", needsAccount: false },
  { value: "friends", icon: "👥", title: "Для друзей", note: "Зайдут только ваши друзья по приложению. Чужие по коду не войдут.", needsAccount: true },
  { value: "open", icon: "🌍", title: "Для всех", note: "Зайдёт любой вошедший в аккаунт. Игра видна во вкладке «Онлайн».", needsAccount: true },
];

// fromOnline: человек пришёл из вкладки «Онлайн» (?open=1).
export function defaultChoice({ fromOnline, authenticated }) {
  if (!fromOnline) return { together: true, access: "code" };
  return { together: false, access: authenticated ? "open" : "code" };
}

// Значение видимости для сервера. «Сидим рядом» — всегда по коду;
// гостю недоступно ничего, кроме «По приглашению».
export function resolveVisibility({ together, access, authenticated }) {
  if (together || !authenticated) return "code";
  return ACCESS.some((o) => o.value === access) ? access : "code";
}

export function isLocked(option, authenticated) {
  return Boolean(option.needsAccount && !authenticated);
}
