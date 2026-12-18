// Защита от лишних перерисовок: опросы приходят каждые несколько секунд, а если
// собрать список заново, все аватарки (картинки) на мгновение пропадают.
// sameSig(host, sig) говорит, рисовали ли мы в этот контейнер ровно то же самое.
// Первый вызов с новой подписью запоминает её и возвращает false (надо рисовать).
const seen = new WeakMap();

export function sameSig(host, sig) {
  const s = typeof sig === "string" ? sig : JSON.stringify(sig);
  if (seen.get(host) === s) return true;
  seen.set(host, s);
  return false;
}

// Забыть подпись (после действия, когда экран надо обязательно перерисовать).
export function forgetSig(host) {
  seen.delete(host);
}
