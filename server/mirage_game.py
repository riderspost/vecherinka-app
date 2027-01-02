"""The rules of «Миражи»: a game of associations with strange pictures.

Everybody holds five picture cards. In every round one player (the
storyteller) secretly picks a card and gives an association for it. The others
put in the card from their own hand that fits it best, the cards are shuffled
and laid out face up, and everybody except the storyteller votes for the one
they think was the storyteller's. The first to 30 points wins.

The server decides everything (the deck, who holds what, whose turn it is, the
points); the phones only show it and report taps. A phone is never sent
anything it is not meant to see: other people's hands, or who put which card
on the table before the result.
"""

import json
import os
import random

from .history import record_room
from .rooms_common import UPLOAD_DIR, clean_str

MIN_PLAYERS = 3
HAND_SIZE = 5
WIN_SCORE = 30
CLUE_MAX_LEN = 60
STORYTELLER_POINTS = 3
GUESS_POINTS = 2  # a correct vote
ALL_OR_NONE_POINTS = 1  # everybody guessed: each guesser gets this (nobody guessed: no points for taking part)
VOTE_ON_YOUR_CARD_POINTS = 1

PHASE_LOBBY = "lobby"
PHASE_CLUE = "clue"
PHASE_PICK = "pick"
PHASE_VOTE = "vote"
PHASE_RESULT = "result"
PHASE_FINISHED = "finished"


class MirageError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def get_state(db, room_id):
    return db.execute("SELECT * FROM mirage_state WHERE room_id = ?", (room_id,)).fetchone()


def get_active_players(db, room_id):
    return db.execute(
        "SELECT * FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL ORDER BY joined_at, rowid",
        (room_id,),
    ).fetchall()


def ensure_state(db, room_id, one_room=False):
    db.execute(
        "INSERT OR IGNORE INTO mirage_state (room_id, phase, one_room) VALUES (?, ?, ?)",
        (room_id, PHASE_LOBBY, int(bool(one_room))),
    )


def set_one_room(db, room, value):
    if room["status"] != "lobby":
        raise MirageError("Настройки меняются только до начала игры")
    if value and room["visibility"] != "code":
        raise MirageError("Режим «сидим рядом» только для игры по коду")
    ensure_state(db, room["id"])
    db.execute("UPDATE mirage_state SET one_room = ? WHERE room_id = ?", (int(bool(value)), room["id"]))
    db.commit()


def remove_upload(filename):
    if not filename:
        return
    try:
        os.remove(os.path.join(UPLOAD_DIR, os.path.basename(filename)))
    except OSError:
        pass


# ---- the deck ----


def _cards_in(db, room_id, state, player_id=None):
    if player_id is None:
        return db.execute(
            "SELECT card_id, player_id, pos FROM mirage_deck WHERE room_id = ? AND state = ? ORDER BY pos, card_id",
            (room_id, state),
        ).fetchall()
    return db.execute(
        "SELECT card_id, player_id, pos FROM mirage_deck WHERE room_id = ? AND state = ? AND player_id = ? "
        "ORDER BY pos, card_id",
        (room_id, state, player_id),
    ).fetchall()


def cards_left_in_deck(db, room_id):
    return db.execute(
        "SELECT COUNT(*) AS c FROM mirage_deck WHERE room_id = ? AND state = 'deck'", (room_id,)
    ).fetchone()["c"]


def _reshuffle_discard(db, room_id):
    ids = [r["card_id"] for r in _cards_in(db, room_id, "discard")]
    random.shuffle(ids)
    for pos, card_id in enumerate(ids):
        db.execute(
            "UPDATE mirage_deck SET state = 'deck', player_id = NULL, pos = ? WHERE room_id = ? AND card_id = ?",
            (pos, room_id, card_id),
        )


def draw_card(db, room_id, player_id):
    """The top card of the deck goes to the player. When the deck is empty, the
    discard pile is shuffled and becomes the deck. Returns the card id or None."""
    top = db.execute(
        "SELECT card_id FROM mirage_deck WHERE room_id = ? AND state = 'deck' ORDER BY pos LIMIT 1", (room_id,)
    ).fetchone()
    if not top:
        _reshuffle_discard(db, room_id)
        top = db.execute(
            "SELECT card_id FROM mirage_deck WHERE room_id = ? AND state = 'deck' ORDER BY pos LIMIT 1", (room_id,)
        ).fetchone()
        if not top:
            return None
    db.execute(
        "UPDATE mirage_deck SET state = 'hand', player_id = ?, pos = 0 WHERE room_id = ? AND card_id = ?",
        (player_id, room_id, top["card_id"]),
    )
    return top["card_id"]


def _fill_hands(db, room_id, players):
    for p in players:
        have = len(_cards_in(db, room_id, "hand", p["id"]))
        for _ in range(HAND_SIZE - have):
            draw_card(db, room_id, p["id"])


def hand_of(db, room_id, player_id):
    return [r["card_id"] for r in _cards_in(db, room_id, "hand", player_id)]


# ---- starting ----


def start_game(db, room):
    players = get_active_players(db, room["id"])
    n = len(players)
    if n < MIN_PLAYERS:
        raise MirageError(f"Нужно минимум {MIN_PLAYERS} игрока")
    card_ids = [r["id"] for r in db.execute("SELECT id FROM mirage_cards WHERE status = 'active'").fetchall()]
    need = n * (HAND_SIZE + 1)
    if len(card_ids) < need:
        raise MirageError(f"В колоде мало карт для {n} игроков: нужно минимум {need}, сейчас {len(card_ids)}")
    random.shuffle(card_ids)
    ensure_state(db, room["id"])
    db.execute("DELETE FROM mirage_deck WHERE room_id = ?", (room["id"],))
    db.execute("DELETE FROM mirage_votes WHERE room_id = ?", (room["id"],))
    for pos, card_id in enumerate(card_ids):
        db.execute(
            "INSERT INTO mirage_deck (room_id, card_id, state, pos) VALUES (?, ?, 'deck', ?)",
            (room["id"], card_id, pos),
        )
    db.execute("UPDATE players SET total_score = 0 WHERE room_id = ?", (room["id"],))
    _fill_hands(db, room["id"], players)
    first = random.choice(players)
    db.execute(
        """UPDATE mirage_state SET phase = ?, round_number = 1, storyteller_id = ?, clue_text = NULL,
           clue_audio = NULL, target_card_id = NULL, result_json = NULL, game_over = 0 WHERE room_id = ?""",
        (PHASE_CLUE, first["id"], room["id"]),
    )
    db.execute("UPDATE rooms SET status = 'playing' WHERE id = ?", (room["id"],))
    db.commit()


# ---- a round ----


def _require_phase(st, phase, message):
    if not st or st["phase"] != phase:
        raise MirageError(message)


def store_clue_audio(db, room, player, filename):
    """Remembers the clip the storyteller recorded (the file is already saved)."""
    st = get_state(db, room["id"])
    if not st or st["phase"] != PHASE_CLUE or st["storyteller_id"] != player["id"]:
        remove_upload(filename)
        raise MirageError("Сейчас запись не нужна")
    if st["one_room"]:
        remove_upload(filename)
        raise MirageError("В этой игре ассоциацию говорят вслух")
    remove_upload(st["clue_audio"])
    db.execute("UPDATE mirage_state SET clue_audio = ? WHERE room_id = ?", (filename, room["id"]))
    db.commit()


def clear_clue_audio(db, room, player):
    st = get_state(db, room["id"])
    if st and st["phase"] == PHASE_CLUE and st["storyteller_id"] == player["id"]:
        remove_upload(st["clue_audio"])
        db.execute("UPDATE mirage_state SET clue_audio = NULL WHERE room_id = ?", (room["id"],))
        db.commit()


def set_clue(db, room, player, card_id, text):
    st = get_state(db, room["id"])
    _require_phase(st, PHASE_CLUE, "Сейчас не время загадывать")
    if st["storyteller_id"] != player["id"]:
        raise MirageError("Сейчас загадывает другой игрок", 403)
    if card_id not in hand_of(db, room["id"], player["id"]):
        raise MirageError("Такой карты у вас нет")
    text = clean_str(text, CLUE_MAX_LEN)
    if not st["one_room"] and not text and not st["clue_audio"]:
        raise MirageError("Напишите ассоциацию или запишите её голосом")
    if st["one_room"]:
        text, audio = None, None
    else:
        audio = st["clue_audio"]
    db.execute(
        "UPDATE mirage_deck SET state = 'table', player_id = ?, pos = 0 WHERE room_id = ? AND card_id = ?",
        (player["id"], room["id"], card_id),
    )
    db.execute(
        "UPDATE mirage_state SET phase = ?, clue_text = ?, clue_audio = ?, target_card_id = ? WHERE room_id = ?",
        (PHASE_PICK, text or None, audio, card_id, room["id"]),
    )
    db.commit()


def placed_players(db, room_id):
    """Ids of the players whose card is on the table (the storyteller included)."""
    return {r["player_id"] for r in _cards_in(db, room_id, "table")}


def _lay_out_table(db, room):
    ids = [r["card_id"] for r in _cards_in(db, room["id"], "table")]
    random.shuffle(ids)
    for pos, card_id in enumerate(ids, start=1):
        db.execute("UPDATE mirage_deck SET pos = ? WHERE room_id = ? AND card_id = ?", (pos, room["id"], card_id))
    db.execute("UPDATE mirage_state SET phase = ? WHERE room_id = ?", (PHASE_VOTE, room["id"]))
    db.commit()


def _place(db, room, player_id, card_id):
    db.execute(
        "UPDATE mirage_deck SET state = 'table', player_id = ?, pos = 0 WHERE room_id = ? AND card_id = ?",
        (player_id, room["id"], card_id),
    )


def _maybe_start_voting(db, room):
    players = get_active_players(db, room["id"])
    if len(placed_players(db, room["id"]) & {p["id"] for p in players}) >= len(players):
        _lay_out_table(db, room)


def place_card(db, room, player, card_id):
    st = get_state(db, room["id"])
    _require_phase(st, PHASE_PICK, "Сейчас карты не кладут")
    if st["storyteller_id"] == player["id"]:
        raise MirageError("Вы уже загадали карту")
    if card_id not in hand_of(db, room["id"], player["id"]):
        raise MirageError("Такой карты у вас нет")
    # changed your mind: the card already on the table goes back to your hand
    db.execute(
        "UPDATE mirage_deck SET state = 'hand', pos = 0 WHERE room_id = ? AND state = 'table' AND player_id = ?",
        (room["id"], player["id"]),
    )
    _place(db, room, player["id"], card_id)
    db.commit()
    _maybe_start_voting(db, room)


def voters_of(db, room_id, st):
    return [p for p in get_active_players(db, room_id) if p["id"] != st["storyteller_id"]]


def votes_of(db, room_id, round_number):
    return db.execute(
        "SELECT voter_id, card_id FROM mirage_votes WHERE room_id = ? AND round_number = ?", (room_id, round_number)
    ).fetchall()


def vote(db, room, player, card_id):
    st = get_state(db, room["id"])
    _require_phase(st, PHASE_VOTE, "Сейчас не голосуют")
    if st["storyteller_id"] == player["id"]:
        raise MirageError("Загадывающий не голосует")
    table = {r["card_id"]: r for r in _cards_in(db, room["id"], "table")}
    if card_id not in table:
        raise MirageError("Этой карты нет на столе")
    if table[card_id]["player_id"] == player["id"]:
        raise MirageError("За свою карту голосовать нельзя")
    # a vote is final: whoever has voted sees the other votes, so changing it would allow to adapt
    if any(v["voter_id"] == player["id"] for v in votes_of(db, room["id"], st["round_number"])):
        raise MirageError("Вы уже проголосовали, голос менять нельзя")
    db.execute(
        "INSERT INTO mirage_votes (room_id, round_number, voter_id, card_id) VALUES (?, ?, ?, ?)",
        (room["id"], st["round_number"], player["id"], card_id),
    )
    db.commit()
    voted = {v["voter_id"] for v in votes_of(db, room["id"], st["round_number"])}
    if all(p["id"] in voted for p in voters_of(db, room["id"], st)):
        _score_round(db, room)


def _add(gains, player_id, points, reason):
    entry = gains.setdefault(player_id, {"points": 0, "reasons": []})
    entry["points"] += points
    entry["reasons"].append(reason)


def _score_round(db, room):
    st = get_state(db, room["id"])
    votes = votes_of(db, room["id"], st["round_number"])
    target = st["target_card_id"]
    table = _cards_in(db, room["id"], "table")
    owner_of = {r["card_id"]: r["player_id"] for r in table}
    guessers = len(votes)
    correct = [v for v in votes if v["card_id"] == target]
    gains = {}
    if 0 < len(correct) < guessers:
        kind = "partial"
        _add(gains, st["storyteller_id"], STORYTELLER_POINTS, f"угадали {len(correct)} из {guessers}")
        for v in correct:
            _add(gains, v["voter_id"], GUESS_POINTS, "угадал(а) карту")
    else:
        kind = "all" if guessers and len(correct) == guessers else "none"
        if kind == "all":
            for v in votes:
                _add(gains, v["voter_id"], ALL_OR_NONE_POINTS, "все угадали")
    for v in votes:
        if v["card_id"] != target:
            _add(gains, owner_of[v["card_id"]], VOTE_ON_YOUR_CARD_POINTS, "голос за твою карту")
    for pid, g in gains.items():
        db.execute(
            "UPDATE players SET total_score = total_score + ? WHERE id = ?", (g["points"], pid)
        )
    result = {
        "kind": kind,
        "targetCardId": target,
        "cards": [
            {
                "pos": r["pos"],
                "cardId": r["card_id"],
                "ownerId": r["player_id"],
                "voterIds": [v["voter_id"] for v in votes if v["card_id"] == r["card_id"]],
            }
            for r in table
        ],
        "gains": gains,
    }
    best = db.execute(
        "SELECT MAX(total_score) AS m FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL",
        (room["id"],),
    ).fetchone()["m"]
    over = int((best or 0) >= WIN_SCORE)
    db.execute(
        "UPDATE mirage_state SET phase = ?, result_json = ?, game_over = ? WHERE room_id = ?",
        (PHASE_RESULT, json.dumps(result, ensure_ascii=False), over, room["id"]),
    )
    db.commit()


def _next_storyteller(db, room_id, current_id):
    """Whoever sits after the current storyteller at the table and is still playing.
    A storyteller who left is still found in the seating, so the turn carries on from
    their place."""
    seating = [
        r["id"]
        for r in db.execute(
            "SELECT id FROM players WHERE room_id = ? AND is_display = 0 ORDER BY joined_at, rowid", (room_id,)
        ).fetchall()
    ]
    active = {p["id"] for p in get_active_players(db, room_id)}
    start = seating.index(current_id) if current_id in seating else -1
    for step in range(1, len(seating) + 1):
        pid = seating[(start + step) % len(seating)]
        if pid in active:
            return pid
    return current_id


def show_points(db, room, expected_round=None):
    """The host moves everybody from the revealed cards to the points of the round."""
    st = get_state(db, room["id"])
    _require_phase(st, PHASE_RESULT, "Раунд ещё не закончен")
    if expected_round is not None and expected_round != st["round_number"]:
        return
    result = json.loads(st["result_json"])
    result["step"] = 2
    db.execute(
        "UPDATE mirage_state SET result_json = ? WHERE room_id = ?",
        (json.dumps(result, ensure_ascii=False), room["id"]),
    )
    db.commit()


def advance(db, room, expected_round=None):
    """From the result of a round to the next round (or to the end of the game)."""
    st = get_state(db, room["id"])
    _require_phase(st, PHASE_RESULT, "Раунд ещё не закончен")
    if expected_round is not None and expected_round != st["round_number"]:
        return  # somebody else has already pressed it
    if st["game_over"]:
        return finish_game(db, room)
    players = get_active_players(db, room["id"])
    remove_upload(st["clue_audio"])
    db.execute(
        "UPDATE mirage_deck SET state = 'discard', player_id = NULL, pos = 0 WHERE room_id = ? AND state = 'table'",
        (room["id"],),
    )
    _fill_hands(db, room["id"], players)
    db.execute(
        """UPDATE mirage_state SET phase = ?, round_number = round_number + 1, storyteller_id = ?, clue_text = NULL,
           clue_audio = NULL, target_card_id = NULL, result_json = NULL WHERE room_id = ?""",
        (PHASE_CLUE, _next_storyteller(db, room["id"], st["storyteller_id"]), room["id"]),
    )
    db.commit()


def skip_lagging(db, room):
    """The host's way out when somebody has wandered off."""
    st = get_state(db, room["id"])
    if not st or st["phase"] in (PHASE_LOBBY, PHASE_FINISHED):
        raise MirageError("Пропускать пока нечего")
    players = get_active_players(db, room["id"])
    if st["phase"] == PHASE_CLUE:
        remove_upload(st["clue_audio"])
        db.execute(
            "UPDATE mirage_state SET storyteller_id = ?, clue_audio = NULL WHERE room_id = ?",
            (_next_storyteller(db, room["id"], st["storyteller_id"]), room["id"]),
        )
        db.commit()
    elif st["phase"] == PHASE_PICK:
        placed = placed_players(db, room["id"])
        for p in players:
            if p["id"] not in placed:
                hand = hand_of(db, room["id"], p["id"])
                if hand:
                    _place(db, room, p["id"], random.choice(hand))
        db.commit()
        _maybe_start_voting(db, room)
    elif st["phase"] == PHASE_VOTE:
        _score_round(db, room)
    else:
        advance(db, room)


def player_left(db, room, player_id):
    """A player left in the middle of the game: the round must not wait for them.

    Their hand goes to the discard pile. A card they already put on the table stays
    there until the round ends (it is just one more card to vote on). A storyteller
    who left before giving the clue hands the turn to the next player, as when the
    host skips them; a storyteller who left later still has the round counted for them.
    """
    st = get_state(db, room["id"])
    if not st or st["phase"] in (PHASE_LOBBY, PHASE_FINISHED):
        return
    db.execute(
        "UPDATE mirage_deck SET state = 'discard', player_id = NULL, pos = 0 "
        "WHERE room_id = ? AND state = 'hand' AND player_id = ?",
        (room["id"], player_id),
    )
    if st["phase"] == PHASE_CLUE and st["storyteller_id"] == player_id:
        remove_upload(st["clue_audio"])
        db.execute(
            "UPDATE mirage_state SET storyteller_id = ?, clue_audio = NULL WHERE room_id = ?",
            (_next_storyteller(db, room["id"], player_id), room["id"]),
        )
    db.commit()
    if st["phase"] == PHASE_PICK:
        _maybe_start_voting(db, room)
    elif st["phase"] == PHASE_VOTE:
        voted = {v["voter_id"] for v in votes_of(db, room["id"], st["round_number"])}
        if all(p["id"] in voted for p in voters_of(db, room["id"], st)):
            _score_round(db, room)


def finish_game(db, room, reason=None):
    db.execute("UPDATE rooms SET status = 'finished', end_reason = ? WHERE id = ?", (reason, room["id"]))
    db.execute("UPDATE mirage_state SET phase = ? WHERE room_id = ?", (PHASE_FINISHED, room["id"]))
    db.commit()
    record_room(db, room)


def card_url(file):
    """Cards that came with the app live in cards/; the ones added through the
    admin panel are stored with the other uploads ("upload:<name>")."""
    if file.startswith("upload:"):
        return f"/uploads/{file[len('upload:'):]}"
    return f"/cards/{file}"
