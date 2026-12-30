// Всё, от чего зависит вид лобби. Если оно не изменилось, лобби не пересобираем.
export function lobbySignature(state, code, opts) {
  const players = state.players.map((p) => [
    p.id, p.name, p.avatarType, p.avatarValue, p.online, p.isHost, p.isDisplay,
    p.relation, p.requested, p.games, p.hasAccount,
  ]);
  return JSON.stringify([
    code, opts.roomPath, opts.tvPath || null, opts.gameTitle, opts.showSteps, opts.stepsTotal, opts.notes || [],
    state.me.id, state.me.isHost, state.me.isDisplay, state.minPlayers, state.canStart,
    state.room.visibility, state.room.deviceMode, state.room.maxPlayers, players,
  ]);
}
