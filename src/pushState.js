// Что показать в строке «Уведомления» на вкладке «Настройки». Чистая функция без обращений к браузеру:
// все факты приходят аргументами, поэтому её легко проверять тестами.
//
// Возвращает { kind, label, hint, action }:
//   kind: 'login' | 'install' | 'unsupported' | 'unavailable' | 'denied' | 'off' | 'on'
//   action: что делает нажатие: 'login' | 'install' | 'enable' | 'disable' | null
export function decidePushState({ signedIn, supported, ios, standalone, permission, serverEnabled, subscribed }) {
  if (!signedIn) {
    return { kind: "login", hint: "Войдите в аккаунт, чтобы получать уведомления", action: "login" };
  }
  if (!supported) {
    if (ios && !standalone) {
      return {
        kind: "install",
        hint: "На iPhone уведомления работают только из приложения: добавьте PLYNGER на экран «Домой»",
        action: "install",
      };
    }
    return { kind: "unsupported", hint: "Этот браузер не умеет присылать уведомления", action: null };
  }
  if (permission === "denied") {
    return {
      kind: "denied",
      hint: "Запрещены в браузере. Разрешите уведомления для PLYNGER в настройках сайта и вернитесь сюда",
      action: null,
    };
  }
  if (serverEnabled === false) {
    return { kind: "unavailable", hint: "Пока недоступно, попробуйте позже", action: null };
  }
  if (permission === "granted" && subscribed) {
    return { kind: "on", hint: "Скажем про запросы в друзья и приглашения в игру", action: "disable" };
  }
  return { kind: "off", hint: "Запросы в друзья и приглашения в игру придут на этот телефон", action: "enable" };
}
