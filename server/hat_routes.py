import json
import time

from flask import Blueprint, request, jsonify, session

from . import hat_game as hg
from .db import get_db
from .relations import add_relations
from .rooms_common import (
    RoomError,
    get_room_or_404,
    get_player_or_404,
    gone_response,
    results_extras,
    player_public,
    players_with_presence,
    pending_claims,
    touch_player,
    create_room_and_host,
)

hat_bp = Blueprint("hat", __name__, url_prefix="/api/hat")


def error(message, status=400):
    return jsonify({"error": message}), status


def _room_or_404(db, code):
    room = get_room_or_404(db, code)
    if not room or room["game_type"] != "hat":
        return None
    return room


def _auth(db, code, token):
    """Returns (room, player, error_response) — exactly one of the last two is set."""
    room = _room_or_404(db, code)
    if not room:
        return None, None, error("Игра не найдена", 404)
    player = get_player_or_404(db, room["id"], token)
    if not player:
        return room, None, gone_response(db, room["id"], token) or error("Игрок не найден", 404)
    return room, player, None


@hat_bp.route("/rooms", methods=["POST"])
def create_room():
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        _room_id, code, token, player_id = create_room_and_host(
            db,
            "hat",
            data.get("name"),
            data.get("avatarType"),
            data.get("avatarValue"),
            created_by_user_id=session.get("user_id"),
            device_id=data.get("deviceId"),
        )
    except RoomError as e:
        return error(e.message, e.status)
    db.commit()
    return jsonify({"code": code, "token": token, "playerId": player_id})


def _action(code, who, fn):
    """Runs one game action for the signed-in player. `who` is "host", "explainer" or None
    (the function itself decides)."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if who == "host" and not player["is_host"]:
        return error("Это может сделать только хост", 403)
    try:
        fn(db, room, player, data)
    except hg.HatError as e:
        return error(e.message, e.status)
    return jsonify({"ok": True})


@hat_bp.route("/rooms/<code>/start", methods=["POST"])
def start_game(code):
    def run(db, room, player, data):
        if room["status"] != "lobby":
            raise hg.HatError("Игра уже началась")
        active = hg.get_active_players(db, room["id"])
        if len(active) < hg.MIN_PLAYERS:
            raise hg.HatError(f"Нужно минимум {hg.MIN_PLAYERS} игрока")
        if len(active) > hg.MAX_PLAYERS:
            raise hg.HatError(f"В «Шляпе» не больше {hg.MAX_PLAYERS} игроков")
        hg.start_game(db, room)

    return _action(code, "host", run)


@hat_bp.route("/rooms/<code>/words", methods=["POST"])
def submit_words(code):
    def run(db, room, player, data):
        if player["is_display"]:
            raise hg.HatError("Экран не пишет слова")
        hg.submit_words(db, room, player, data.get("words"))

    return _action(code, None, run)


@hat_bp.route("/rooms/<code>/advance", methods=["POST"])
def advance(code):
    return _action(code, "host", lambda db, room, player, data: hg.advance(db, room))


@hat_bp.route("/rooms/<code>/start-turn", methods=["POST"])
def start_turn(code):
    return _action(code, None, lambda db, room, player, data: hg.start_turn(db, room, player))


@hat_bp.route("/rooms/<code>/guess", methods=["POST"])
def guess(code):
    return _action(code, None, lambda db, room, player, data: hg.mark_guessed(db, room, player))


@hat_bp.route("/rooms/<code>/skip-word", methods=["POST"])
def skip_word(code):
    return _action(
        code,
        None,
        lambda db, room, player, data: hg.skip_word(db, room, player, violation=bool(data.get("violation"))),
    )


@hat_bp.route("/rooms/<code>/bad-word", methods=["POST"])
def bad_word(code):
    return _action(code, None, lambda db, room, player, data: hg.bad_word(db, room, player))


@hat_bp.route("/rooms/<code>/review-word", methods=["POST"])
def review_word(code):
    return _action(
        code, "host", lambda db, room, player, data: hg.review_word(db, room, data.get("wordId"), data.get("verdict"))
    )


@hat_bp.route("/rooms/<code>/violation", methods=["POST"])
def violation(code):
    return _action(code, None, lambda db, room, player, data: hg.vote_violation(db, room, player))


@hat_bp.route("/rooms/<code>/team-name", methods=["POST"])
def team_name(code):
    return _action(code, None, lambda db, room, player, data: hg.set_team_name(db, room, player, data.get("name")))


@hat_bp.route("/rooms/<code>/end-turn", methods=["POST"])
def end_turn(code):
    return _action(code, None, lambda db, room, player, data: hg.end_turn(db, room, player))


@hat_bp.route("/rooms/<code>/skip-turn", methods=["POST"])
def skip_turn(code):
    """Host's way out when somebody has wandered off."""
    return _action(code, "host", lambda db, room, player, data: hg.skip_turn(db, room))


@hat_bp.route("/rooms/<code>/end", methods=["POST"])
def end_game(code):
    def run(db, room, player, data):
        if room["status"] != "playing":
            raise hg.HatError("Игра сейчас не идёт")
        hg.finish_game(db, room, "host")

    return _action(code, "host", run)


@hat_bp.route("/rooms/<code>/rebalance", methods=["POST"])
def rebalance(code):
    """The host picks the team for a player who stayed alone when their partner left."""
    return _action(
        code,
        "host",
        lambda db, room, player, data: hg.rebalance(db, room, data.get("playerId"), data.get("teamIdx")),
    )


# ---- what a phone is shown ----


def _team_view(db, room, teams, scores, st):
    result = []
    rows = {
        r["team_idx"]: r for r in db.execute("SELECT * FROM hat_teams WHERE room_id = ?", (room["id"],)).fetchall()
    }
    for idx in sorted(rows):
        s = scores.get(idx, {"total": 0, "rounds": {}})
        frozen = bool(rows[idx]["frozen"])
        if frozen:
            # a team that fell apart stays in the table with its points, but takes no more turns
            former = db.execute(
                """SELECT p.*, m.team_idx FROM hat_members m JOIN players p ON p.id = m.player_id
                   WHERE m.room_id = ? AND COALESCE(m.origin_team, m.team_idx) = ? ORDER BY m.order_idx""",
                (room["id"], idx),
            ).fetchall()
            people = []
            for p in former:
                item = player_public(p)
                item["left"] = p["left_at"] is not None
                people.append(item)
        else:
            people = [player_public(p) for p in teams.get(idx, [])]
        result.append(
            {
                "idx": idx,
                "name": rows[idx]["name"],
                "players": people,
                "frozen": frozen,
                "score": s["total"],
                "roundScores": {str(k): v for k, v in s["rounds"].items()},
            }
        )
    return result


def _rebalance_view(db, room, st, team_view):
    """For a player left alone in a pair: where the host can move them."""
    pend = hg.pending_ids(st)
    if not pend:
        return None
    pid = pend[0]
    who = db.execute("SELECT * FROM players WHERE id = ?", (pid,)).fetchone()
    old_idx = hg.team_of(db, room["id"], pid)
    playable = set(hg.playable_teams(db, room["id"]))
    options = [t for t in team_view if t["idx"] in playable and t["idx"] != old_idx]
    old = next((t for t in team_view if t["idx"] == old_idx), None)
    # the old team is named after the pair it was, not after the one who stayed
    old_names = [
        r["name"]
        for r in db.execute(
            """SELECT p.name FROM hat_members m JOIN players p ON p.id = m.player_id
               WHERE m.room_id = ? AND COALESCE(m.origin_team, m.team_idx) = ? ORDER BY m.order_idx""",
            (room["id"], old_idx),
        ).fetchall()
    ]
    return {
        "playerId": pid,
        "name": who["name"] if who else "?",
        "waiting": len(pend),
        "options": [
            {"idx": t["idx"], "name": t["name"], "score": t["score"], "players": [p["name"] for p in t["players"]]}
            for t in options
        ],
        "oldTeam": (
            {"idx": old["idx"], "name": old["name"], "score": old["score"], "players": old_names}
            if old
            else None
        ),
    }


def _build_hat_state(db, room, player):
    st = hg.get_state(db, room["id"])
    if not st:
        return None
    active = hg.get_active_players(db, room["id"])
    phase = st["phase"]
    done = hg.words_done_by(db, room["id"])
    me_done = done.get(player["id"], 0) >= hg.WORDS_PER_PLAYER
    hat = {
        "phase": phase,
        "roundNumber": st["round_number"],
        "totalRounds": hg.TOTAL_ROUNDS,
        "turnSeconds": hg.TURN_SECONDS,
        "wordsPerPlayer": hg.WORDS_PER_PLAYER,
        "serverNow": time.time(),
    }
    if st["round_number"]:
        hat["round"] = hg.ROUNDS_INFO[st["round_number"] - 1]
    hat["roundsInfo"] = hg.ROUNDS_INFO

    if phase == hg.PHASE_WRITING:
        hat["writing"] = {
            "players": [
                {"id": p["id"], "done": done.get(p["id"], 0) >= hg.WORDS_PER_PLAYER} for p in active
            ],
            "doneCount": sum(1 for p in active if done.get(p["id"], 0) >= hg.WORDS_PER_PLAYER),
            "total": len(active),
            "meDone": me_done,
        }
        if me_done:
            # only a player's own words are ever sent back to them
            hat["writing"]["myWords"] = [
                r["text"]
                for r in db.execute(
                    "SELECT text FROM hat_words WHERE room_id = ? AND author_id = ? ORDER BY rowid",
                    (room["id"], player["id"]),
                ).fetchall()
            ]
        return hat

    teams = hg.team_members(db, room["id"])
    scores = hg.team_scores(db, room["id"])
    hat["teams"] = _team_view(db, room, teams, scores, st)
    hat["rebalance"] = _rebalance_view(db, room, st, hat["teams"])
    mine = next((idx for idx, members in teams.items() if any(m["id"] == player["id"] for m in members)), None)
    hat["myTeam"] = mine
    hat["wordsTotal"] = db.execute("SELECT COUNT(*) AS c FROM hat_words WHERE room_id = ?", (room["id"],)).fetchone()["c"]
    hat["wordsInHat"] = len(hg.words_in_hat(db, room["id"]))
    hat["currentTeam"] = st["current_team"]
    hat["explainerId"] = st["explainer_id"]
    hat["isExplainer"] = st["explainer_id"] == player["id"]
    hat["guesserId"] = st["guesser_id"]
    hat["isGuesser"] = bool(st["guesser_id"]) and st["guesser_id"] == player["id"]
    hat["turnNumber"] = st["turn_number"]
    if st["last_turn_json"]:
        hat["lastTurn"] = json.loads(st["last_turn_json"])

    if phase == hg.PHASE_TURN_RESULT:
        # words set aside in round 1: everybody sees the review, only the host marks
        held = hg.held_words(db, room["id"])
        if held:
            names = {p["id"]: p["name"] for p in active}
            hat["review"] = {
                "canReview": bool(player["is_host"]),
                "words": [
                    {
                        "id": w["id"],
                        "text": w["text"],
                        "author": names.get(w["author_id"]),
                        "verdict": w["review"] or hg.REVIEW_NORMAL,
                    }
                    for w in held
                ],
            }

    if phase == hg.PHASE_TURN_RUNNING:
        hat["turnStartedAt"] = st["turn_started_at"]
        # the word is shown to the explainer only
        if st["explainer_id"] == player["id"] and st["current_word_id"]:
            word = db.execute("SELECT text FROM hat_words WHERE id = ?", (st["current_word_id"],)).fetchone()
            hat["currentWord"] = word["text"] if word else None
        # what has been guessed in this turn so far is no secret any more
        rows = db.execute(
            """SELECT e.kind, e.points, e.note, w.text FROM hat_events e LEFT JOIN hat_words w ON w.id = e.word_id
               WHERE e.room_id = ? AND e.round_number = ? AND e.turn_number = ? ORDER BY e.rowid""",
            (room["id"], st["round_number"], st["turn_number"]),
        ).fetchall()
        hat["turn"] = {
            "guessed": [r["text"] for r in rows if r["kind"] == "guessed"],
            "skipped": sum(1 for r in rows if r["kind"] == "skipped"),
            "violations": sum(1 for r in rows if r["kind"] == "violation"),
            "points": sum(r["points"] for r in rows),
        }
        # the latest word that went back into the hat (skip or reported violation)
        back = [r for r in rows if r["kind"] in ("skipped", "violation")]
        if back:
            hat["turn"]["lastBack"] = {"kind": back[-1]["kind"], "count": len(back), "note": back[-1]["note"]}
        voters = hg.violation_voters(db, room["id"], st)
        votes = hg.violation_votes(db, room["id"], st)
        hat["violation"] = {
            "canVote": player["id"] in {p["id"] for p in voters},
            "voted": player["id"] in votes,
            "votes": len(votes),
            "need": hg.votes_needed(voters),
            "voters": len(voters),
        }
    return hat


def _build_state(db, room, player):
    players = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND left_at IS NULL ORDER BY joined_at", (room["id"],)
    ).fetchall()
    active = [p for p in players if not p["is_display"]]
    state = {
        "room": {"code": room["code"], "status": room["status"], "deviceMode": room["device_mode"], "together": bool(room["together"])},
        "players": add_relations(db, players_with_presence(players), players, player),
        "me": player_public(player),
        "canStart": room["status"] == "lobby" and hg.MIN_PLAYERS <= len(active) <= hg.MAX_PLAYERS,
        "minPlayers": hg.MIN_PLAYERS,
        "maxPlayers": hg.MAX_PLAYERS,
    }
    if player["is_host"]:
        state["pendingClaims"] = pending_claims(db, room["id"])
    if room["status"] in ("playing", "finished"):
        state["hat"] = _build_hat_state(db, room, player)
    state.update(results_extras(db, room))
    return state


@hat_bp.route("/rooms/<code>/state", methods=["GET"])
def state(code):
    db = get_db()
    room, player, err = _auth(db, code, request.args.get("token"))
    if err:
        return err
    touch_player(db, player)
    if room["status"] == "playing":
        hg.tick(db, room)
    return jsonify(_build_state(db, room, player))
