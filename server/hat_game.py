"""The rules of «Шляпа»: everyone writes words, the words go into a hat, the
players are split into teams, and over three rounds the teams take turns
explaining words from the hat to their own team, 30 seconds a turn.

The server decides everything (whose turn it is, which word, how much time is
left); the phones only show it and report taps.
"""

import json
import random
import re
import threading
import time

from .history import record_room
from .rooms_common import gen_id

MIN_PLAYERS = 4
MAX_PLAYERS = 12
WORDS_PER_PLAYER = 5
TURN_SECONDS = 30
# The explainer's phone ends the turn itself when time is up; if it is lost,
# the next poll of anyone ends it this much later.
TURN_GRACE_SECONDS = 3
TOTAL_ROUNDS = 3
MIN_WORD_LEN = 2
MAX_WORD_LEN = 25

PHASE_WRITING = "writing"
PHASE_TEAMS = "teams"
PHASE_ROUND_INTRO = "round_intro"
PHASE_TURN_READY = "turn_ready"
PHASE_TURN_RUNNING = "turn_running"
PHASE_TURN_RESULT = "turn_result"
PHASE_ROUND_RESULT = "round_result"

ROUNDS_INFO = [
    {
        "title": "Объясняйте словами",
        "rule": "Объясняйте слово любыми словами. Нельзя называть само слово и однокоренные слова.",
        "violation": "Назвали однокоренное слово",
    },
    {
        "title": "Только жесты",
        "rule": "Показывайте слово жестами и мимикой. Нельзя произносить никакие звуки.",
        "violation": "Прозвучал звук",
    },
    {
        "title": "Одно слово",
        "rule": "Скажите про слово ровно одно слово. Нельзя называть само слово и однокоренные слова.",
        "violation": "Сказали больше одного слова или однокоренное",
    },
]

# The host's verdict on a word that was set aside as "maybe against the rules".
REVIEW_NORMAL = "normal"
REVIEW_BAD = ("bad", "proper", "not_noun", "invented")

_lock = threading.Lock()

# A single word: letters, with a hyphen allowed inside ("кто-то", "веб-камера")
_WORD_RE = re.compile(r"^[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*$")


class HatError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---- words ----


def normalize_word(raw):
    """One clean word, lower case, or HatError."""
    if not isinstance(raw, str):
        raise HatError("Слово должно быть текстом")
    word = " ".join(raw.split()).lower()
    if not word:
        raise HatError("Заполните все слова")
    if " " in word:
        raise HatError(f"«{word}»: нужно одно слово, без пробелов")
    if len(word) < MIN_WORD_LEN:
        raise HatError(f"«{word}» слишком короткое")
    if len(word) > MAX_WORD_LEN:
        raise HatError(f"«{word[:12]}…» слишком длинное")
    if not _WORD_RE.match(word):
        raise HatError(f"«{word}»: только буквы, без цифр и знаков")
    return word


def clean_words(raw_words):
    if not isinstance(raw_words, list) or len(raw_words) != WORDS_PER_PLAYER:
        raise HatError(f"Нужно написать ровно {WORDS_PER_PLAYER} слов")
    words = [normalize_word(w) for w in raw_words]
    seen = set()
    for w in words:
        if w in seen:
            raise HatError(f"Слово «{w}» повторяется")
        seen.add(w)
    return words


# ---- reading the state ----


def get_state(db, room_id):
    return db.execute("SELECT * FROM hat_state WHERE room_id = ?", (room_id,)).fetchone()


def get_active_players(db, room_id):
    return db.execute(
        "SELECT * FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL ORDER BY joined_at",
        (room_id,),
    ).fetchall()


def words_done_by(db, room_id):
    """player_id -> how many words they have put in the hat."""
    rows = db.execute(
        "SELECT author_id, COUNT(*) AS c FROM hat_words WHERE room_id = ? GROUP BY author_id", (room_id,)
    ).fetchall()
    return {r["author_id"]: r["c"] for r in rows}


def team_members(db, room_id):
    """team_idx -> player rows in their turn order."""
    rows = db.execute(
        """SELECT m.team_idx, m.order_idx, p.* FROM hat_members m
           JOIN players p ON p.id = m.player_id
           WHERE m.room_id = ? AND p.left_at IS NULL ORDER BY m.team_idx, m.order_idx""",
        (room_id,),
    ).fetchall()
    teams = {}
    for r in rows:
        teams.setdefault(r["team_idx"], []).append(r)
    return teams


def team_scores(db, room_id):
    """{team_idx: {"total": n, "rounds": {round_number: n}}} from the event log."""
    out = {}
    for r in db.execute(
        "SELECT team_idx, round_number, SUM(points) AS p FROM hat_events WHERE room_id = ? "
        "GROUP BY team_idx, round_number",
        (room_id,),
    ).fetchall():
        t = out.setdefault(r["team_idx"], {"total": 0, "rounds": {}})
        t["total"] += r["p"]
        t["rounds"][r["round_number"]] = r["p"]
    return out


def words_in_hat(db, room_id):
    return db.execute(
        "SELECT * FROM hat_words WHERE room_id = ? AND state = 'hat'", (room_id,)
    ).fetchall()


# ---- the game ----


def start_game(db, room):
    db.execute(
        "INSERT OR REPLACE INTO hat_state (room_id, phase) VALUES (?, ?)", (room["id"], PHASE_WRITING)
    )
    db.execute("UPDATE rooms SET status = 'playing' WHERE id = ?", (room["id"],))
    db.commit()


def submit_words(db, room, player, raw_words):
    """Puts (or replaces) this player's words. When the last player is done,
    the teams are drawn."""
    with _lock:
        st = get_state(db, room["id"])
        if not st or st["phase"] != PHASE_WRITING:
            raise HatError("Слова уже не принимаются")
        words = clean_words(raw_words)
        db.execute("DELETE FROM hat_words WHERE room_id = ? AND author_id = ?", (room["id"], player["id"]))
        for w in words:
            db.execute(
                "INSERT INTO hat_words (id, room_id, author_id, text) VALUES (?, ?, ?, ?)",
                (gen_id(), room["id"], player["id"], w),
            )
        db.commit()
        _form_teams_if_ready(db, room)


def _form_teams_if_ready(db, room):
    players = get_active_players(db, room["id"])
    done = words_done_by(db, room["id"])
    if len(players) < MIN_PLAYERS or any(done.get(p["id"], 0) < WORDS_PER_PLAYER for p in players):
        return False
    ids = [p["id"] for p in players]
    random.shuffle(ids)
    # teams of two; with an odd number of players the last team has three
    groups = [ids[i : i + 2] for i in range(0, len(ids) - len(ids) % 2, 2)]
    if len(ids) % 2:
        groups[-1].append(ids[-1])
    db.execute("DELETE FROM hat_members WHERE room_id = ?", (room["id"],))
    db.execute("DELETE FROM hat_teams WHERE room_id = ?", (room["id"],))
    for t_idx, group in enumerate(groups):
        db.execute("INSERT INTO hat_teams (room_id, team_idx) VALUES (?, ?)", (room["id"], t_idx))
        for o_idx, pid in enumerate(group):
            db.execute(
                "INSERT INTO hat_members (room_id, player_id, team_idx, order_idx, origin_team) VALUES (?, ?, ?, ?, ?)",
                (room["id"], pid, t_idx, o_idx, t_idx),
            )
    db.execute("UPDATE hat_state SET phase = ? WHERE room_id = ?", (PHASE_TEAMS, room["id"]))
    db.commit()
    return True


def remove_player_words(db, room, player_id):
    """A player left before the game started: their words go with them, and the
    game may now be ready to begin."""
    with _lock:
        db.execute("DELETE FROM hat_words WHERE room_id = ? AND author_id = ?", (room["id"], player_id))
        db.commit()
        st = get_state(db, room["id"])
        if st and st["phase"] == PHASE_WRITING:
            _form_teams_if_ready(db, room)


def advance(db, room):
    """The host moves on: from the teams to the first round, from a round's
    rules to its first turn, from a turn's result to the next turn (or to the
    round's overall results if the hat is empty), from a round's result to the
    next round."""
    with _lock:
        st = get_state(db, room["id"])
        _require_not_paused(st)
        if st["phase"] == PHASE_TEAMS:
            _start_round(db, room, 1, first_team=_playable_from(db, room["id"], 0))
        elif st["phase"] == PHASE_ROUND_INTRO:
            _prepare_turn(db, room, st["current_team"])
        elif st["phase"] == PHASE_TURN_RESULT:
            _settle_held_words(db, room)
            if not words_in_hat(db, room["id"]):
                db.execute(
                    "UPDATE hat_state SET phase = ? WHERE room_id = ?",
                    (PHASE_ROUND_RESULT, room["id"]),
                )
                db.commit()
            else:
                _prepare_turn(db, room, st["current_team"])
        elif st["phase"] == PHASE_ROUND_RESULT:
            if st["round_number"] >= TOTAL_ROUNDS:
                finish_game(db, room)
            else:
                _start_round(
                    db, room, st["round_number"] + 1, first_team=_playable_from(db, room["id"], st["current_team"])
                )
        else:
            raise HatError("Сейчас нечего продолжать")


def held_words(db, room_id):
    return db.execute(
        "SELECT * FROM hat_words WHERE room_id = ? AND state = 'held' ORDER BY rowid", (room_id,)
    ).fetchall()


def _settle_held_words(db, room):
    """The host moved on: words found bad leave the game, the rest go back into the hat."""
    for w in held_words(db, room["id"]):
        banned = w["review"] in REVIEW_BAD
        db.execute("UPDATE hat_words SET state = ?, review = NULL WHERE id = ?", ("banned" if banned else "hat", w["id"]))
    db.commit()


def review_word(db, room, word_id, verdict):
    """The host's verdict on a word set aside in round 1."""
    with _lock:
        st = get_state(db, room["id"])
        if st["phase"] != PHASE_TURN_RESULT:
            raise HatError("Слова разбирают после хода")
        if verdict != REVIEW_NORMAL and verdict not in REVIEW_BAD:
            raise HatError("Неизвестный вердикт")
        w = db.execute(
            "SELECT * FROM hat_words WHERE id = ? AND room_id = ? AND state = 'held'", (word_id, room["id"])
        ).fetchone()
        if not w:
            raise HatError("Этого слова нет в списке")
        db.execute("UPDATE hat_words SET review = ? WHERE id = ?", (verdict, word_id))
        db.commit()


def bad_word(db, room, player):
    """Round 1 only: the explainer sets aside a word that may break the rules
    (a proper name, not a noun, made up). It goes neither back into the hat
    nor into the guessed ones, and costs nothing; the host decides after the turn."""
    with _lock:
        st = _require_running(db, room, player)
        if st["round_number"] != 1:
            raise HatError("Плохое слово можно отметить только в первом раунде")
        if not st["current_word_id"]:
            raise HatError("Слова закончились")
        _log(db, room, st, "held", 0)
        db.execute("UPDATE hat_words SET state = 'held', review = NULL WHERE id = ?", (st["current_word_id"],))
        db.commit()
        if not _draw_word(db, room):
            _end_turn(db, room, "hat_empty")


def _start_round(db, room, number, first_team):
    # all the words are back in the hat for every round
    # (words the host found against the rules stay out)
    db.execute("UPDATE hat_words SET state = 'hat' WHERE room_id = ? AND state != 'banned'", (room["id"],))
    db.execute(
        """UPDATE hat_state SET phase = ?, round_number = ?, current_team = ?, explainer_id = NULL, guesser_id = NULL,
           current_word_id = NULL, turn_started_at = NULL, last_turn_json = NULL WHERE room_id = ?""",
        (PHASE_ROUND_INTRO, number, first_team, room["id"]),
    )
    db.commit()


def _pair_for(db, room_id, team_idx):
    """(explainer_id, guesser_id): the word is explained to one teammate. The
    pairs go round the team: A->B, B->C, C->A (in a team of two: A->B, B->A)."""
    members = team_members(db, room_id).get(team_idx, [])
    if not members:
        return None, None
    turns = db.execute(
        "SELECT turns_played FROM hat_teams WHERE room_id = ? AND team_idx = ?", (room_id, team_idx)
    ).fetchone()
    i = (turns["turns_played"] if turns else 0) % len(members)
    guesser = members[(i + 1) % len(members)]["id"] if len(members) > 1 else None
    return members[i]["id"], guesser


def _explainer_for(db, room_id, team_idx):
    return _pair_for(db, room_id, team_idx)[0]


def _prepare_turn(db, room, team_idx):
    explainer, guesser = _pair_for(db, room["id"], team_idx)
    db.execute(
        """UPDATE hat_state SET phase = ?, current_team = ?, explainer_id = ?, guesser_id = ?, current_word_id = NULL,
           turn_started_at = NULL WHERE room_id = ?""",
        (PHASE_TURN_READY, team_idx, explainer, guesser, room["id"]),
    )
    db.commit()


def start_turn(db, room, player):
    with _lock:
        st = get_state(db, room["id"])
        _require_not_paused(st)
        if st["phase"] != PHASE_TURN_READY:
            raise HatError("Сейчас не время начинать ход")
        if st["explainer_id"] != player["id"]:
            raise HatError("Сейчас загадывает другой игрок")
        db.execute(
            "UPDATE hat_state SET phase = ?, turn_number = turn_number + 1, turn_started_at = ? WHERE room_id = ?",
            (PHASE_TURN_RUNNING, time.time(), room["id"]),
        )
        db.commit()
        _draw_word(db, room)


def _draw_word(db, room, avoid_id=None):
    """The next word from the hat (not the one just put back, unless it is the only one)."""
    hat = words_in_hat(db, room["id"])
    pool = [w for w in hat if w["id"] != avoid_id] or hat
    if not pool:
        db.execute("UPDATE hat_state SET current_word_id = NULL WHERE room_id = ?", (room["id"],))
        db.commit()
        return None
    word = random.choice(pool)
    db.execute("UPDATE hat_state SET current_word_id = ? WHERE room_id = ?", (word["id"], room["id"]))
    db.commit()
    return word


def _require_running(db, room, player):
    st = get_state(db, room["id"])
    if st["phase"] != PHASE_TURN_RUNNING:
        raise HatError("Сейчас идёт не ход")
    if st["explainer_id"] != player["id"]:
        raise HatError("Сейчас загадывает другой игрок")
    if _time_left(st) < -TURN_GRACE_SECONDS:
        # the turn is over already; settle it and tell the phone
        _end_turn(db, room, "time")
        raise HatError("Время вышло")
    return st


def _time_left(st):
    return st["turn_started_at"] + TURN_SECONDS - time.time()


def _log(db, room, st, kind, points, note=None):
    db.execute(
        """INSERT INTO hat_events (id, room_id, round_number, turn_number, team_idx, explainer_id, word_id, kind, points, note)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (gen_id(), room["id"], st["round_number"], st["turn_number"], st["current_team"], st["explainer_id"],
         st["current_word_id"], kind, points, note),
    )


def mark_guessed(db, room, player):
    with _lock:
        st = _require_running(db, room, player)
        if not st["current_word_id"]:
            raise HatError("Слова закончились")
        _log(db, room, st, "guessed", 1)
        db.execute("UPDATE hat_words SET state = 'guessed' WHERE id = ?", (st["current_word_id"],))
        db.commit()
        if not _draw_word(db, room):
            _end_turn(db, room, "hat_empty")


def violation_voters(db, room_id, st):
    """Who may report a violation: the players of the other teams (not the
    team that is playing)."""
    own = {p["id"] for p in team_members(db, room_id).get(st["current_team"], [])}
    return [p for p in get_active_players(db, room_id) if p["id"] not in own]


def votes_needed(voters):
    """More than half of the voters."""
    return len(voters) // 2 + 1


def violation_votes(db, room_id, st):
    if not st["current_word_id"]:
        return set()
    rows = db.execute(
        "SELECT player_id FROM hat_votes WHERE room_id = ? AND turn_number = ? AND word_id = ?",
        (room_id, st["turn_number"], st["current_word_id"]),
    ).fetchall()
    return {r["player_id"] for r in rows}


def vote_violation(db, room, player):
    """A player of another team reports a violation. When more than half of the
    other teams' players did, the word goes back into the hat for -1, as if the
    explainer had skipped it."""
    with _lock:
        st = get_state(db, room["id"])
        if st["phase"] != PHASE_TURN_RUNNING:
            raise HatError("Сейчас идёт не ход")
        if _time_left(st) < -TURN_GRACE_SECONDS:
            _end_turn(db, room, "time")
            raise HatError("Время вышло")
        voters = violation_voters(db, room["id"], st)
        if player["id"] not in {p["id"] for p in voters}:
            raise HatError("Нарушение отмечают игроки других команд")
        if not st["current_word_id"]:
            raise HatError("Слова закончились")
        db.execute(
            "INSERT OR IGNORE INTO hat_votes (room_id, turn_number, word_id, player_id) VALUES (?, ?, ?, ?)",
            (room["id"], st["turn_number"], st["current_word_id"], player["id"]),
        )
        count = len(violation_votes(db, room["id"], st))
        if count >= votes_needed(voters):
            _log(db, room, st, "violation", -1, note=f"{count} из {len(voters)}")
            db.execute(
                "DELETE FROM hat_votes WHERE room_id = ? AND turn_number = ?", (room["id"], st["turn_number"])
            )
            db.commit()
            _draw_word(db, room, avoid_id=st["current_word_id"])
        else:
            db.commit()


def set_team_name(db, room, player, name):
    with _lock:
        st = get_state(db, room["id"])
        if st["phase"] not in (PHASE_TEAMS, PHASE_ROUND_INTRO):
            raise HatError("Название можно задать, пока команды собираются")
        mine = next(
            (idx for idx, members in team_members(db, room["id"]).items() if any(m["id"] == player["id"] for m in members)),
            None,
        )
        if mine is None:
            raise HatError("Вы не в команде")
        clean = re.sub(r"\s+", " ", (name or "").strip())
        if clean and (len(clean) < 2 or len(clean) > 24):
            raise HatError("Название: от 2 до 24 символов")
        db.execute(
            "UPDATE hat_teams SET name = ? WHERE room_id = ? AND team_idx = ?",
            (clean or None, room["id"], mine),
        )
        db.commit()


def skip_word(db, room, player, violation=False):
    """The word goes back into the hat and costs a point; the explainer draws another."""
    with _lock:
        st = _require_running(db, room, player)
        if not st["current_word_id"]:
            raise HatError("Слова закончились")
        _log(db, room, st, "violation" if violation else "skipped", -1)
        db.commit()
        _draw_word(db, room, avoid_id=st["current_word_id"])


def end_turn(db, room, player=None):
    """The turn's time is up (called by the explainer's phone) or the host ends it."""
    with _lock:
        st = get_state(db, room["id"])
        if st["phase"] != PHASE_TURN_RUNNING:
            return False
        is_host = bool(player and player["is_host"])
        is_explainer = bool(player and st["explainer_id"] == player["id"])
        if not (is_host or is_explainer):
            raise HatError("Ход заканчивает тот, кто загадывает")
        if _time_left(st) > 0.5 and not is_host:
            raise HatError("Время ещё не вышло")
        _end_turn(db, room, "time" if _time_left(st) <= 0.5 else "host")
        return True


def tick(db, room):
    """Called on every state read: a turn whose phone vanished ends by itself."""
    with _lock:
        st = get_state(db, room["id"])
        if st and st["phase"] == PHASE_TURN_RUNNING and _time_left(st) < -TURN_GRACE_SECONDS:
            _end_turn(db, room, "time")


def _turn_summary(db, room_id, st):
    rows = db.execute(
        """SELECT e.kind, e.points, w.text FROM hat_events e LEFT JOIN hat_words w ON w.id = e.word_id
           WHERE e.room_id = ? AND e.round_number = ? AND e.turn_number = ? ORDER BY e.rowid""",
        (room_id, st["round_number"], st["turn_number"]),
    ).fetchall()
    return {
        "teamIdx": st["current_team"],
        "explainerId": st["explainer_id"],
        "guessed": [r["text"] for r in rows if r["kind"] == "guessed"],
        "skipped": sum(1 for r in rows if r["kind"] == "skipped"),
        "violations": sum(1 for r in rows if r["kind"] == "violation"),
        "held": sum(1 for r in rows if r["kind"] == "held"),
        "points": sum(r["points"] for r in rows),
    }


def _end_turn(db, room, reason):
    st = get_state(db, room["id"])
    summary = _turn_summary(db, room["id"], st)
    summary["reason"] = reason
    # the word in play (if any) simply stays in the hat
    db.execute(
        "UPDATE hat_teams SET turns_played = turns_played + 1 WHERE room_id = ? AND team_idx = ?",
        (room["id"], st["current_team"]),
    )
    teams_count = db.execute("SELECT COUNT(*) AS c FROM hat_teams WHERE room_id = ?", (room["id"],)).fetchone()["c"]
    next_team = (st["current_team"] + 1) % max(teams_count, 1)
    # PHASE_TURN_RESULT: everyone sees the turn's outcome on a dedicated
    # screen; the host's "Далее" decides whether the next stop is another
    # turn (advance) or the round's overall results (also advance, gated on
    # words_in_hat below).
    db.execute(
        """UPDATE hat_state SET phase = ?, last_turn_json = ?, current_team = ?,
           explainer_id = NULL, guesser_id = NULL, current_word_id = NULL, turn_started_at = NULL WHERE room_id = ?""",
        (PHASE_TURN_RESULT, json.dumps(summary, ensure_ascii=False), next_team, room["id"]),
    )
    db.commit()


def skip_turn(db, room):
    """Host's way out when a player is away: the turn passes without points."""
    with _lock:
        st = get_state(db, room["id"])
        if st["phase"] not in (PHASE_TURN_READY, PHASE_TURN_RUNNING):
            raise HatError("Сейчас нечего пропускать")
        if st["phase"] == PHASE_TURN_READY:
            # nobody played: still count it, so the next time another teammate explains
            db.execute(
                "UPDATE hat_state SET turn_number = turn_number + 1 WHERE room_id = ?", (room["id"],)
            )
            db.commit()
        _end_turn(db, room, "skipped")


def finish_game(db, room, reason=None):
    db.execute("UPDATE rooms SET status = 'finished', end_reason = ? WHERE id = ?", (reason, room["id"]))
    db.execute(
        "UPDATE hat_state SET phase = ?, pending_rebalance = NULL WHERE room_id = ?",
        (PHASE_ROUND_RESULT, room["id"]),
    )
    db.commit()
    record_room(db, room)


# ---- a player leaves after the teams are drawn ----


def pending_ids(st):
    """Players who stayed alone in a pair and wait for the host to pick their team."""
    raw = (st["pending_rebalance"] if st else None) or ""
    return [x for x in raw.split(",") if x]


def _set_pending(db, room, ids):
    db.execute(
        "UPDATE hat_state SET pending_rebalance = ? WHERE room_id = ?",
        (",".join(ids) or None, room["id"]),
    )
    db.commit()


def _require_not_paused(st):
    if st and pending_ids(st):
        raise HatError("Игра на паузе: ждём, пока ведущий выберет команду")


def _team_rows(db, room_id):
    return db.execute("SELECT * FROM hat_teams WHERE room_id = ? ORDER BY team_idx", (room_id,)).fetchall()


def _can_play(db, room_id, team_idx, members=None, team=None):
    """A team takes turns when it has at least two players and is not frozen."""
    members = members if members is not None else team_members(db, room_id)
    team = team or db.execute(
        "SELECT * FROM hat_teams WHERE room_id = ? AND team_idx = ?", (room_id, team_idx)
    ).fetchone()
    return bool(team) and not team["frozen"] and len(members.get(team_idx, [])) >= 2


def playable_teams(db, room_id):
    members = team_members(db, room_id)
    return [t["team_idx"] for t in _team_rows(db, room_id) if _can_play(db, room_id, t["team_idx"], members, t)]


def _playable_from(db, room_id, idx):
    """The first team from idx (going round) that can take a turn; idx itself if none can."""
    teams = [t["team_idx"] for t in _team_rows(db, room_id)]
    playable = set(playable_teams(db, room_id))
    if not teams or not playable:
        return idx
    ordered = sorted(teams, key=lambda t: (t < idx, t))
    return next((t for t in ordered if t in playable), idx)


def team_of(db, room_id, player_id):
    row = db.execute(
        "SELECT team_idx FROM hat_members WHERE room_id = ? AND player_id = ?", (room_id, player_id)
    ).fetchone()
    return row["team_idx"] if row else None


def _freeze(db, room_id, team_idx):
    db.execute("UPDATE hat_teams SET frozen = 1 WHERE room_id = ? AND team_idx = ?", (room_id, team_idx))


def _settle_after_change(db, room):
    """The teams changed: a team that cannot walk any more is passed over, a turn that
    was waiting for someone who is gone is prepared again, and with fewer than two
    teams able to walk the game ends."""
    st = get_state(db, room["id"])
    if len(playable_teams(db, room["id"])) < 2:
        finish_game(db, room, "min_players")
        return
    if pending_ids(st):
        return
    cur = st["current_team"]
    if st["phase"] == PHASE_TURN_RUNNING:
        return  # the turn ends by its timer; the next team is chosen then
    if not _can_play(db, room["id"], cur):
        cur = _playable_from(db, room["id"], cur)
        db.execute("UPDATE hat_state SET current_team = ? WHERE room_id = ?", (cur, room["id"]))
        db.commit()
        if st["phase"] == PHASE_TURN_READY:
            _prepare_turn(db, room, cur)
    elif st["phase"] == PHASE_TURN_READY:
        # the pair may have lost its explainer or guesser
        active = {p["id"] for p in get_active_players(db, room["id"])}
        if st["explainer_id"] not in active or st["guesser_id"] not in active:
            _prepare_turn(db, room, cur)


def player_left(db, room, player_id):
    """Somebody left the game after the teams were drawn (nothing is paid back: their
    words stay in the hat and their team's points stay in the table)."""
    with _lock:
        st = get_state(db, room["id"])
        if not st or st["phase"] == PHASE_WRITING:
            return
        idx = team_of(db, room["id"], player_id)
        pending = [p for p in pending_ids(st) if p != player_id]
        if idx is not None:
            left = team_members(db, room["id"]).get(idx, [])
            if not left:
                _freeze(db, room["id"], idx)
            elif len(left) == 1:
                # a pair lost one: the one who stayed cannot play alone
                pending.append(left[0]["id"])
        _set_pending(db, room, pending)
        _settle_after_change(db, room)


def _place_player(db, room, player_id, team_idx):
    """Moves a lone player into a team (it becomes a team of three) and goes on."""
    old = team_of(db, room["id"], player_id)
    nxt = db.execute(
        "SELECT COALESCE(MAX(order_idx), -1) + 1 AS n FROM hat_members WHERE room_id = ? AND team_idx = ?",
        (room["id"], team_idx),
    ).fetchone()["n"]
    db.execute(
        "UPDATE hat_members SET team_idx = ?, order_idx = ? WHERE room_id = ? AND player_id = ?",
        (team_idx, nxt, room["id"], player_id),
    )
    if old is not None and old != team_idx:
        _freeze(db, room["id"], old)
    st = get_state(db, room["id"])
    _set_pending(db, room, [p for p in pending_ids(st) if p != player_id])
    _settle_after_change(db, room)


def rebalance(db, room, player_id, team_idx):
    """The host picks the team for a player who stayed alone in a pair."""
    with _lock:
        st = get_state(db, room["id"])
        if not st or player_id not in pending_ids(st):
            raise HatError("Этого игрока не нужно переводить")
        options = [
            t
            for t in playable_teams(db, room["id"])
            if not any(m["id"] == player_id for m in team_members(db, room["id"]).get(t, []))
        ]
        if team_idx not in options:
            raise HatError("В эту команду перевести нельзя")
        _place_player(db, room, player_id, team_idx)
