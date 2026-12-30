// Анимационные отбивки «Реверса» между этапами раунда (как в Миражах).
// Пять моментов (ещё «три записи на стол» перед голосованием): перед записью исходника (кассета, без отсчёта),
// после исходника (волна переворачивается), после записи ответа
// (плёнка склеивается скотчем), после голосования (штамп, а при «не могу
// угадать» шкала жюри). Нажатие в любом месте пропускает отбивку.

const REDUCED = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function node(className, html) {
  const el = document.createElement("div");
  el.className = className;
  if (html !== undefined) el.innerHTML = html;
  return el;
}

function escape(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

function bars(count) {
  let out = "";
  for (let i = 0; i < count; i++) out += `<i style="animation-delay:${(i * 0.07).toFixed(2)}s"></i>`;
  return out;
}

// Что показывать в каждый из моментов. `text` приходит уже без разметки.
function scene(kind, opts) {
  if (kind === "start") {
    return {
      ms: 2000,
      html: `<div class="rv-il-tape spin"><div class="rv-il-reel l"></div><div class="rv-il-reel r"></div></div>
        <div class="rv-il-title">${escape(opts.title)}</div>
        <div class="rv-il-sub">${escape(opts.sub)}</div>`,
    };
  }
  if (kind === "flip") {
    return {
      ms: 2000,
      html: `<div class="rv-il-bars flip">${bars(11)}</div>
        <div class="rv-il-title">Переворачиваем</div>
        <div class="rv-il-sub">Теперь запись звучит наоборот</div>`,
    };
  }
  if (kind === "glue") {
    return {
      ms: 2200,
      html: `<div class="rv-il-strips"><div class="sl s1"></div><div class="sl s2"></div><div class="sl s3"></div><div class="tp t1"></div><div class="tp t2"></div></div>
        <div class="rv-il-title">Клеим плёнку</div>
        <div class="rv-il-sub">Куски ответа сращиваются скотчем</div>`,
    };
  }
  if (kind === "vote") {
    return {
      ms: 2400,
      html: `<div class="rv-il-table"><div class="cs c1"><b>1</b>Оригинал</div><div class="cs c2"><b>2</b>Наоборот</div><div class="cs c3"><b>3</b>Отгадка</div></div>
        <div class="rv-il-title">${escape(opts.title || "Сравниваем три записи")}</div>
        <div class="rv-il-sub">${escape(opts.sub || "")}</div>`,
    };
  }
  if (kind === "stamp") {
    return {
      ms: 2200,
      html: `<div class="rv-il-stamp${opts.good ? "" : " bad"}">${escape(opts.word)}</div>
        <div class="rv-il-title">${escape(opts.title)}</div>
        <div class="rv-il-sub">${escape(opts.sub)}</div>`,
    };
  }
  // jury: шкала голосов «загадка нормальная» после «не могу угадать»
  const total = Math.max(1, opts.total);
  const pct = Math.round((opts.yes / total) * 100);
  return {
    ms: 2600,
    html: `<div class="rv-il-ring" style="--target:${pct}%"><span>${opts.yes} из ${opts.total}</span></div>
      <div class="rv-il-title">${opts.accepted ? "Жюри: загадка нормальная" : "Жюри: слишком сложная"}</div>
      <div class="rv-il-sub">${escape(opts.sub)}</div>`,
  };
}

// Показывает отбивку поверх экрана; возвращает { cancel }.
export function playInterlude(kind, opts = {}) {
  const { ms, html } = scene(kind, opts);
  const overlay = node("rv-il" + (REDUCED() ? " calm" : ""), `<div class="rv-il-body">${html}</div>`);
  document.body.appendChild(overlay);

  const timers = [];
  let gone = false;
  const finish = () => {
    if (gone) return;
    gone = true;
    timers.forEach(clearTimeout);
    overlay.classList.add("out");
    setTimeout(() => overlay.remove(), 400);
  };
  overlay.addEventListener("click", finish);
  timers.push(setTimeout(finish, REDUCED() ? Math.min(ms, 1200) : ms));

  return {
    cancel() {
      if (gone) return;
      gone = true;
      timers.forEach(clearTimeout);
      overlay.remove();
    },
  };
}

// Какая отбивка нужна при переходе между двумя состояниями игры (или null).
export function interludeKind(prev, cur) {
  if (!prev || !cur) return null;
  if (prev.status !== "playing" && cur.status === "playing" && cur.phase === "recording_original") return "start";
  if (prev.status !== "playing" || cur.status !== "playing") return null;
  if (cur.round !== prev.round) return cur.phase === "recording_original" ? "start" : null;
  if (cur.phase === prev.phase) return null;
  if (prev.phase === "recording_original" && cur.phase === "recording_imitation") return "flip";
  if (prev.phase === "recording_imitation" && (cur.phase === "guessing" || cur.phase === "recording_guess")) return "glue";
  if (prev.phase === "recording_guess" && cur.phase === "voting") return "vote";
  if (cur.phase === "reveal") return "result";
  return null;
}
