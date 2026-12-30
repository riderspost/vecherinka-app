// Every game the home screen offers. Adding a game means adding one entry
// here (plus its own pages and routes): the games list, the "my rooms" tab
// and the status labels all read from this table.
//   id        value of rooms.game_type on the server
//   path      the game's own start page
//   roomPath  where an existing room of this game lives
//   modes     where it is played: "inperson" (all in one room), "remote" (online);
//             a game can have both and then shows up under both filters
//   min       the fewest players the game needs
//   max       the most players (the same cap for every kind of game; open games may choose less)
//   tone      which gradient the tile wears (t1..t4 in styles.css); tones
//             repeat when there are more games than gradients
export const GAMES = [
  {
    id: "sentence",
    path: "/sentence",
    roomPath: (code) => `/r/${code}`,
    emoji: "✏️",
    title: "Панчер",
    desc: "Придумывайте смешные продолжения фраз и голосуйте за лучшие",
    modes: ["inperson", "remote"],
    min: 4,
    max: 16,
    tone: 1,
  },
  {
    id: "fanty",
    path: "/fanty",
    roomPath: (code) => `/fanty/r/${code}`,
    emoji: "🍾",
    title: "Слабо?!",
    desc: "Крутите бутылочку: правда, действие или командные фанты",
    modes: ["inperson"],
    min: 2,
    tone: 2,
  },
  {
    id: "reverse",
    path: "/reverse",
    roomPath: (code) => `/reverse/r/${code}`,
    emoji: "⏪",
    title: "Реверс",
    desc: "Фраза звучит задом наперёд. Повторите на слух и узнайте, что загадано",
    modes: ["inperson", "remote"],
    min: 2,
    max: 12,
    tone: 3,
  },
  {
    id: "hat",
    path: "/hat",
    roomPath: (code) => `/hat/r/${code}`,
    emoji: "🎩",
    title: "Шляпа",
    desc: "Слова в шляпе: объясняйте их команде словами, жестами и одним словом",
    modes: ["inperson"],
    min: 4,
    tone: 4,
  },
  {
    id: "mirage",
    path: "/mirage",
    roomPath: (code) => `/mirage/r/${code}`,
    emoji: "🌀",
    title: "Миражи",
    desc: "Странные картинки: дайте ассоциацию так, чтобы угадали не все",
    modes: ["inperson", "remote"],
    min: 3,
    max: 8,
    tone: 1,
  },
];

export const MODE_LABEL = {
  inperson: "Вместе",
  remote: "Удалённо",
};

export function gameById(id) {
  return GAMES.find((g) => g.id === id) || GAMES[0];
}

export function playersWord(n) {
  const last = n % 10;
  const tens = n % 100;
  if (tens >= 11 && tens <= 14) return `${n} игроков`;
  if (last === 1) return `${n} игрок`;
  if (last >= 2 && last <= 4) return `${n} игрока`;
  return `${n} игроков`;
}

// The sentence game keeps every round phase in room.status, the other games
// only use lobby/playing/finished.
const ROOM_STATUS = {
  lobby: { text: "в лобби, ждём игроков", live: false },
  playing: { text: "игра идёт", live: true },
  finished: { text: "игра завершена", live: false },
  answering: { text: "игра идёт", live: true },
  voting: { text: "игра идёт", live: true },
  voting_results: { text: "игра идёт", live: true },
  round_results: { text: "игра идёт", live: true },
  overall_results: { text: "игра идёт", live: true },
  final_results: { text: "игра завершена", live: false },
};

export function roomStatus(status) {
  return ROOM_STATUS[status] || { text: status, live: false };
}
