async function request(method, path, body) {
  const opts = { method, headers: {} };
  if (body instanceof FormData) {
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  let data = null;
  try {
    data = await res.json();
  } catch (e) {
    data = null;
  }
  if (!res.ok) {
    const message = (data && data.error) || "Ошибка сети";
    const err = new Error(message);
    if (data && typeof data === "object") Object.assign(err, data);
    // A genuine server response (even an error one) reached us — status is
    // what lets callers tell "the server says you're not in this room
    // anymore" apart from a network blip, which never gets this far and so
    // never sets it.
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  createRoom: (payload) => request("POST", "/api/rooms", payload),
  joinRoom: (code, payload) => request("POST", `/api/rooms/${code}/join`, payload),
  // «Активная игра»: сводка для участника и краткие данные о чужой игре по коду
  summary: (code, token) => request("GET", `/api/rooms/${code}/summary?token=${encodeURIComponent(token)}`),
  preview: (code) => request("GET", `/api/rooms/${code}/preview`),
  getTakenEmojis: (code) => request("GET", `/api/rooms/${code}/taken-emojis`),
  myRooms: () => request("GET", "/api/my-rooms"),
  resumeRoom: (code) => request("POST", `/api/rooms/${code}/resume`),
  getState: (code, token) =>
    request("GET", `/api/rooms/${code}/state?token=${encodeURIComponent(token)}`),
  startGame: (code, token) => request("POST", `/api/rooms/${code}/start`, { token }),
  next: (code, token) => request("POST", `/api/rooms/${code}/next`, { token }),
  submitAnswer: (code, token, roundPromptId, answerText) =>
    request("POST", `/api/rooms/${code}/submit`, {
      token,
      roundPromptId,
      answerText,
    }),
  vote: (code, token, submissionId) =>
    request("POST", `/api/rooms/${code}/vote`, { token, submissionId }),
  uploadAvatar: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("POST", "/api/upload-avatar", form);
  },
  contact: (email, message) => request("POST", "/api/contact", { email, message }),
  discardRoom: (code, token) => request("POST", `/api/rooms/${code}/discard`, { token }),
  // A player leaves the game for good (the host can't: the host ends the game)
  leaveGame: (code, token) => request("POST", `/api/rooms/${code}/leave`, { token }),
  endGame: (code, token) => request("POST", `/api/rooms/${code}/end`, { token }),
  // Taking a lost seat back (sentence and reverse games)
  getSeats: (code) => request("GET", `/api/rooms/${code}/seats`),
  createClaim: (code, playerId, deviceId) => request("POST", `/api/rooms/${code}/claims`, { playerId, deviceId }),
  getClaim: (code, claimId, secret) =>
    request("GET", `/api/rooms/${code}/claims/${claimId}?secret=${encodeURIComponent(secret)}`),
  resolveClaim: (code, token, claimId, approve) =>
    request("POST", `/api/rooms/${code}/claims/${claimId}/resolve`, { token, approve }),
  changeProfile: (code, token, profile) => request("POST", `/api/rooms/${code}/profile`, { token, ...profile }),
  kickPlayer: (code, token, playerId) => request("POST", `/api/rooms/${code}/kick`, { token, playerId }),
};

// Whether the signed-in account is the testing one (the only one that gets the
// testing aids). Learned from the session; refreshed on sign-in and sign-out.
let testerAccount = false;
export function isTester() {
  return testerAccount;
}

// Whether the signed-in account is a paid one (a guest never is).
let paidAccount = false;
export function isPaid() {
  return paidAccount;
}

// Whether anybody is signed in (as opposed to a guest).
let signedIn = false;
export function isSignedIn() {
  return signedIn;
}

export const authApi = {
  register: (email, password) => request("POST", "/api/auth/register", { email, password, acceptTerms: true }),
  login: async (email, password) => {
    const res = await request("POST", "/api/auth/login", { email, password });
    await authApi.session().catch(() => {});
    return res;
  },
  logout: async () => {
    const res = await request("POST", "/api/auth/logout");
    testerAccount = false;
    paidAccount = false;
    signedIn = false;
    return res;
  },
  session: async () => {
    const res = await request("GET", "/api/auth/session");
    testerAccount = Boolean(res && res.isTester);
    paidAccount = Boolean(res && res.isPaid);
    signedIn = Boolean(res && res.authenticated);
    return res;
  },
  forgotPassword: (email) => request("POST", "/api/auth/forgot-password", { email }),
  resetPassword: (token, password) => request("POST", "/api/auth/reset-password", { token, password }),
  verifyEmail: (email, code) => request("POST", "/api/auth/verify-email", { email, code }),
  resendCode: (email) => request("POST", "/api/auth/resend-code", { email }),
  updateProfile: (name, avatarType, avatarValue) =>
    request("POST", "/api/auth/profile", { name, avatarType, avatarValue }),
};

// Монеты: баланс и история (только для вошедшего игрока)
// История игр: мои завершённые игры по 20 штук, cursor — из прошлого ответа
export const historyApi = {
  list: (cursor) => request("GET", "/api/history" + (cursor ? `?cursor=${encodeURIComponent(cursor)}` : "")),
};

export const coinsApi = {
  balance: () => request("GET", "/api/coins/balance"),
  history: () => request("GET", "/api/coins/history"),
  markSeen: () => request("POST", "/api/coins/seen"),
};

export const fantyApi = {
  createRoom: (payload) => request("POST", "/api/fanty/rooms", payload),
  addLocalPlayer: (code, token, name, avatarType, avatarValue, gender) =>
    request("POST", `/api/fanty/rooms/${code}/local-players`, { token, name, avatarType, avatarValue, gender }),
  removePlayer: (code, token, playerId) =>
    request("DELETE", `/api/fanty/rooms/${code}/players/${playerId}?token=${encodeURIComponent(token)}`),
  start: (code, token) => request("POST", `/api/fanty/rooms/${code}/start`, { token }),
  getState: (code, token) =>
    request("GET", `/api/fanty/rooms/${code}/state?token=${encodeURIComponent(token)}`),
  spin: (code, token) => request("POST", `/api/fanty/rooms/${code}/spin`, { token }),
  choose: (code, token, choice) => request("POST", `/api/fanty/rooms/${code}/choose`, { token, choice }),
  startPerformance: (code, token) => request("POST", `/api/fanty/rooms/${code}/start-performance`, { token }),
  spinPartner: (code, token) => request("POST", `/api/fanty/rooms/${code}/spin-partner`, { token }),
  resolve: (code, token, counted, photoFilenames) =>
    request("POST", `/api/fanty/rooms/${code}/resolve`, { token, counted, photoFilenames }),
  uploadPhoto: (code, file) => {
    const form = new FormData();
    form.append("file", file);
    return request("POST", `/api/fanty/rooms/${code}/upload-photo`, form);
  },
  uploadRecording: (code, token, blob) => {
    const form = new FormData();
    form.append("token", token);
    form.append("file", blob, "recording.wav");
    return request("POST", `/api/fanty/rooms/${code}/upload-recording`, form);
  },
  recordingFailed: (code, token) => {
    const form = new FormData();
    form.append("token", token);
    form.append("failed", "1");
    return request("POST", `/api/fanty/rooms/${code}/upload-recording`, form);
  },
  allDares: (code, token) => request("GET", `/api/fanty/rooms/${code}/all-dares?token=${encodeURIComponent(token)}`),
  forceDare: (code, token, dareId) => request("POST", `/api/fanty/rooms/${code}/force-dare`, { token, dareId }),
  end: (code, token) => request("POST", `/api/fanty/rooms/${code}/end`, { token }),
  discard: (code, token) => request("POST", `/api/fanty/rooms/${code}/discard`, { token }),
  likeDare: (dareId) => request("POST", `/api/fanty/dares/${dareId}/like`),
  unlikeDare: (dareId) => request("POST", `/api/fanty/dares/${dareId}/unlike`),
  submit: (payload) => request("POST", "/api/fanty/submit", payload),
  checkSimilar: (type, text) => request("POST", "/api/fanty/check-similar", { type, text }),
  uploadIdeaAudio: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("POST", "/api/fanty/upload-idea-audio", form);
  },
  mySubmissions: () => request("GET", "/api/fanty/my-submissions"),
  withdrawSubmission: (type, id) => request("DELETE", `/api/fanty/my-submissions/${type}/${id}`),
};

function uploadAudio(code, token, kind, blob, index) {
  const form = new FormData();
  form.append("token", token);
  if (index !== undefined) form.append("index", String(index));
  form.append("file", blob, "recording.wav");
  return request("POST", `/api/reverse/rooms/${code}/${kind}`, form);
}

export const mirageApi = {
  createRoom: (payload) => request("POST", "/api/mirage/rooms", payload),
  settings: (code, token, oneRoom) => request("POST", `/api/mirage/rooms/${code}/settings`, { token, oneRoom }),
  start: (code, token) => request("POST", `/api/mirage/rooms/${code}/start`, { token }),
  getState: (code, token) => request("GET", `/api/mirage/rooms/${code}/state?token=${encodeURIComponent(token)}`),
  clue: (code, token, cardId, text) => request("POST", `/api/mirage/rooms/${code}/clue`, { token, cardId, text }),
  uploadClue: (code, token, blob) => {
    const form = new FormData();
    form.append("token", token);
    form.append("file", blob, "clue.wav");
    return request("POST", `/api/mirage/rooms/${code}/upload-clue`, form);
  },
  clearClueAudio: (code, token) => request("POST", `/api/mirage/rooms/${code}/clear-clue-audio`, { token }),
  place: (code, token, cardId) => request("POST", `/api/mirage/rooms/${code}/place`, { token, cardId }),
  vote: (code, token, cardId) => request("POST", `/api/mirage/rooms/${code}/vote`, { token, cardId }),
  showPoints: (code, token, roundNumber) => request("POST", `/api/mirage/rooms/${code}/show-points`, { token, roundNumber }),
  advance: (code, token, roundNumber) => request("POST", `/api/mirage/rooms/${code}/advance`, { token, roundNumber }),
  skip: (code, token) => request("POST", `/api/mirage/rooms/${code}/skip`, { token }),
  end: (code, token) => request("POST", `/api/mirage/rooms/${code}/end`, { token }),
  // a player's own picture for the deck: it waits for the admin's decision
  submitCard: (blob) => {
    const form = new FormData();
    form.append("file", blob, "card.jpg");
    form.append("confirmed", "1");
    return request("POST", "/api/mirage/cards/submit", form);
  },
  myCards: () => request("GET", "/api/mirage/my-cards"),
  withdrawCard: (id) => request("DELETE", `/api/mirage/my-cards/${id}`),
};

export const hatApi = {
  createRoom: (payload) => request("POST", "/api/hat/rooms", payload),
  start: (code, token) => request("POST", `/api/hat/rooms/${code}/start`, { token }),
  getState: (code, token) => request("GET", `/api/hat/rooms/${code}/state?token=${encodeURIComponent(token)}`),
  submitWords: (code, token, words) => request("POST", `/api/hat/rooms/${code}/words`, { token, words }),
  advance: (code, token) => request("POST", `/api/hat/rooms/${code}/advance`, { token }),
  startTurn: (code, token) => request("POST", `/api/hat/rooms/${code}/start-turn`, { token }),
  guess: (code, token) => request("POST", `/api/hat/rooms/${code}/guess`, { token }),
  skipWord: (code, token, violation) => request("POST", `/api/hat/rooms/${code}/skip-word`, { token, violation }),
  badWord: (code, token) => request("POST", `/api/hat/rooms/${code}/bad-word`, { token }),
  reviewWord: (code, token, wordId, verdict) => request("POST", `/api/hat/rooms/${code}/review-word`, { token, wordId, verdict }),
  violation: (code, token) => request("POST", `/api/hat/rooms/${code}/violation`, { token }),
  teamName: (code, token, name) => request("POST", `/api/hat/rooms/${code}/team-name`, { token, name }),
  endTurn: (code, token) => request("POST", `/api/hat/rooms/${code}/end-turn`, { token }),
  skipTurn: (code, token) => request("POST", `/api/hat/rooms/${code}/skip-turn`, { token }),
  end: (code, token) => request("POST", `/api/hat/rooms/${code}/end`, { token }),
  rebalance: (code, token, playerId, teamIdx) =>
    request("POST", `/api/hat/rooms/${code}/rebalance`, { token, playerId, teamIdx }),
};

export const reverseApi = {
  createRoom: (payload) => request("POST", "/api/reverse/rooms", payload),
  start: (code, token) => request("POST", `/api/reverse/rooms/${code}/start`, { token }),
  getState: (code, token) =>
    request("GET", `/api/reverse/rooms/${code}/state?token=${encodeURIComponent(token)}`),
  uploadOriginal: (code, token, blob) => uploadAudio(code, token, "original", blob),
  uploadImitation: (code, token, blob, index) => uploadAudio(code, token, "imitation", blob, index),
  uploadGuess: (code, token, blob) => uploadAudio(code, token, "guess", blob),
  giveUp: (code, token) => request("POST", `/api/reverse/rooms/${code}/giveup`, { token }),
  vote: (code, token, accept) => request("POST", `/api/reverse/rooms/${code}/vote`, { token, accept }),
  answer: (code, token, optionIndex) =>
    request("POST", `/api/reverse/rooms/${code}/answer`, { token, optionIndex }),
  reveal: (code, token) => request("POST", `/api/reverse/rooms/${code}/reveal`, { token }),
  next: (code, token) => request("POST", `/api/reverse/rooms/${code}/next`, { token }),
  skip: (code, token) => request("POST", `/api/reverse/rooms/${code}/skip`, { token }),
  end: (code, token) => request("POST", `/api/reverse/rooms/${code}/end`, { token }),
};

// Друзья внутри игры: значки, «＋ В друзья», приглашения друзей «в сети»
export const friendsGameApi = {
  befriend: (code, token, playerId) => request("POST", `/api/rooms/${code}/players/${playerId}/befriend`, { token }),
  invitable: (code, token) => request("GET", `/api/rooms/${code}/invitable?token=${encodeURIComponent(token)}`),
  invite: (code, token, userIds) => request("POST", `/api/rooms/${code}/invite`, { token, userIds }),
  invites: () => request("GET", "/api/invites"),
  dismiss: (id) => request("POST", `/api/invites/${id}/dismiss`),
  decline: (id) => request("POST", `/api/invites/${id}/decline`),
  declines: (code, token) => request("GET", `/api/rooms/${code}/invite-declines?token=${encodeURIComponent(token)}`),
};

// Онлайн: список открытых игр, блокировки, приватность, «Сыграть ещё раз»
export const onlineApi = {
  games: (game) => request("GET", `/api/online/games${game ? `?game=${encodeURIComponent(game)}` : ""}`),
  blocks: () => request("GET", "/api/blocks"),
  unblock: (id) => request("POST", `/api/blocks/${id}/remove`),
  blockPlayer: (code, token, playerId) => request("POST", `/api/rooms/${code}/players/${playerId}/block`, { token }),
  unblockPlayer: (code, token, playerId) => request("POST", `/api/rooms/${code}/players/${playerId}/unblock`, { token }),
  // Жалобу принимает модерация (server/moderation.py): reason = abuse | content | spam | other
  reportPlayer: (code, token, playerId, reason, comment) =>
    request("POST", `/api/rooms/${code}/players/${playerId}/report`, { token, reason, comment }),
  privacy: () => request("GET", "/api/privacy"),
  setPrivacy: (invitePolicy) => request("POST", "/api/privacy", { invitePolicy }),
  rematch: (code, token) => request("POST", `/api/rooms/${code}/rematch`, { token }),
};

// Друзья: список, запросы, личная ссылка-приглашение в приложение
export const friendsApi = {
  list: () => request("GET", "/api/friends"),
  summary: () => request("GET", "/api/friends/summary"),
  invite: () => request("GET", "/api/friends/invite"),
  inviteInfo: (code) => request("GET", `/api/friends/invite/${encodeURIComponent(code)}`),
  claimInvite: (code) => request("POST", "/api/friends/invite-claim", { code }),
  // { userId } (человек из игры) или { inviteCode } (по личной ссылке)
  request: (payload) => request("POST", "/api/friends/requests", payload),
  accept: (requestId) => request("POST", `/api/friends/requests/${requestId}/accept`),
  dropRequest: (requestId) => request("DELETE", `/api/friends/requests/${requestId}`),
  remove: (friendId) => request("DELETE", `/api/friends/${encodeURIComponent(friendId)}`),
};

// Web Push: ключ сервера и подписка этого устройства
export const pushApi = {
  key: () => request("GET", "/api/push/key"),
  subscribe: (subscription) => request("POST", "/api/push/subscribe", subscription),
  unsubscribe: (endpoint) => request("POST", "/api/push/unsubscribe", { endpoint }),
  status: (endpoint) => request("GET", `/api/push/status?endpoint=${encodeURIComponent(endpoint)}`),
};
