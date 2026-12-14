CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  reset_token TEXT,
  reset_token_expires_at TEXT,
  email_verified INTEGER NOT NULL DEFAULT 1,
  verification_code TEXT,
  verification_code_expires_at TEXT
);

CREATE TABLE IF NOT EXISTS rooms (
  id TEXT PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  status TEXT NOT NULL DEFAULT 'lobby',
  current_round INTEGER NOT NULL DEFAULT 0,
  voting_index INTEGER NOT NULL DEFAULT 0,
  phase_started_at TEXT,
  game_type TEXT NOT NULL DEFAULT 'sentence',
  device_mode TEXT NOT NULL DEFAULT 'remote',
  created_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS players (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  token TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  avatar_type TEXT NOT NULL DEFAULT 'emoji',
  avatar_value TEXT NOT NULL DEFAULT '🙂',
  is_host INTEGER NOT NULL DEFAULT 0,
  is_display INTEGER NOT NULL DEFAULT 0,
  total_score REAL NOT NULL DEFAULT 0,
  gender TEXT,
  joined_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- A player who lost their session asks to take their seat back; the host
-- approves. The new token is handed over once, to whoever knows `secret`.
CREATE TABLE IF NOT EXISTS seat_claims (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  secret TEXT NOT NULL,
  device_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  new_token TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS prompts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS round_groups (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  group_index INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS round_group_members (
  group_id TEXT NOT NULL REFERENCES round_groups(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  PRIMARY KEY (group_id, player_id)
);

CREATE TABLE IF NOT EXISTS round_prompts (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  group_id TEXT NOT NULL REFERENCES round_groups(id) ON DELETE CASCADE,
  prompt_id INTEGER NOT NULL REFERENCES prompts(id),
  order_index INTEGER NOT NULL,
  voting_done INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY,
  round_prompt_id TEXT NOT NULL REFERENCES round_prompts(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  answer_text TEXT NOT NULL,
  points REAL NOT NULL DEFAULT 0,
  submitted_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(round_prompt_id, player_id)
);

CREATE TABLE IF NOT EXISTS votes (
  id TEXT PRIMARY KEY,
  round_prompt_id TEXT NOT NULL REFERENCES round_prompts(id) ON DELETE CASCADE,
  submission_id TEXT NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
  voter_player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  UNIQUE(round_prompt_id, voter_player_id)
);

CREATE INDEX IF NOT EXISTS idx_players_room ON players(room_id);
CREATE INDEX IF NOT EXISTS idx_round_groups_room_round ON round_groups(room_id, round_number);
CREATE INDEX IF NOT EXISTS idx_round_prompts_room_round ON round_prompts(room_id, round_number);
CREATE INDEX IF NOT EXISTS idx_submissions_round_prompt ON submissions(round_prompt_id);
CREATE INDEX IF NOT EXISTS idx_votes_round_prompt ON votes(round_prompt_id);

-- Фанты

CREATE TABLE IF NOT EXISTS fanty_dares (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'solo',
  status TEXT NOT NULL DEFAULT 'active',
  created_by_player_id TEXT REFERENCES players(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  mixed_pair INTEGER NOT NULL DEFAULT 0,
  music_filename TEXT,
  has_timer INTEGER NOT NULL DEFAULT 0,
  timer_seconds INTEGER NOT NULL DEFAULT 60,
  has_recording INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fanty_dare_locations (
  dare_id INTEGER NOT NULL REFERENCES fanty_dares(id) ON DELETE CASCADE,
  location TEXT NOT NULL,
  PRIMARY KEY (dare_id, location)
);

CREATE TABLE IF NOT EXISTS fanty_dare_categories (
  dare_id INTEGER NOT NULL REFERENCES fanty_dares(id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  PRIMARY KEY (dare_id, category)
);

CREATE TABLE IF NOT EXISTS fanty_truths (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'active',
  created_by_player_id TEXT REFERENCES players(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS fanty_truth_categories (
  truth_id INTEGER NOT NULL REFERENCES fanty_truths(id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  PRIMARY KEY (truth_id, category)
);

CREATE TABLE IF NOT EXISTS fanty_settings (
  room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
  game_mode TEXT NOT NULL,
  location TEXT NOT NULL,
  categories TEXT NOT NULL,
  pick_mode TEXT NOT NULL DEFAULT 'fair',
  pair_mode TEXT NOT NULL DEFAULT 'any'
);

CREATE TABLE IF NOT EXISTS fanty_state (
  room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
  phase TEXT NOT NULL DEFAULT 'ready_to_spin',
  next_spinner_id TEXT REFERENCES players(id) ON DELETE SET NULL,
  current_picked_id TEXT REFERENCES players(id) ON DELETE SET NULL,
  current_partner_id TEXT REFERENCES players(id) ON DELETE SET NULL,
  current_choice TEXT,
  current_content_type TEXT,
  current_dare_id INTEGER REFERENCES fanty_dares(id),
  current_truth_id INTEGER REFERENCES fanty_truths(id),
  round_number INTEGER NOT NULL DEFAULT 0,
  picked_cycle TEXT NOT NULL DEFAULT '[]',
  performance_started_at TEXT,
  recording_filename TEXT,
  recording_failed INTEGER NOT NULL DEFAULT 0,
  forced_dare_id INTEGER
);

CREATE TABLE IF NOT EXISTS fanty_rounds (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  picked_player_id TEXT NOT NULL REFERENCES players(id),
  partner_player_id TEXT REFERENCES players(id),
  choice TEXT,
  content_type TEXT NOT NULL,
  dare_id INTEGER REFERENCES fanty_dares(id),
  truth_id INTEGER REFERENCES fanty_truths(id),
  counted INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  recording_filename TEXT
);

CREATE TABLE IF NOT EXISTS fanty_round_photos (
  id TEXT PRIMARY KEY,
  round_id TEXT NOT NULL REFERENCES fanty_rounds(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  order_index INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_fanty_rounds_room ON fanty_rounds(room_id);
CREATE INDEX IF NOT EXISTS idx_fanty_round_photos_round ON fanty_round_photos(round_id);
CREATE INDEX IF NOT EXISTS idx_fanty_dare_locations_dare ON fanty_dare_locations(dare_id);
CREATE INDEX IF NOT EXISTS idx_fanty_dare_categories_dare ON fanty_dare_categories(dare_id);
CREATE INDEX IF NOT EXISTS idx_fanty_truth_categories_truth ON fanty_truth_categories(truth_id);

-- Наоборот (аудио-игра: фраза записывается, переворачивается, повторяется на слух)

-- Блок — набор похожих фраз. В раунде загадывается одна случайная фраза
-- блока, а в вариантах ответа — она и ещё три случайные из того же блока.
CREATE TABLE IF NOT EXISTS reverse_blocks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS reverse_phrases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL UNIQUE,
  decoys TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'active',
  block_id INTEGER REFERENCES reverse_blocks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reverse_state (
  room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
  total_rounds INTEGER NOT NULL DEFAULT 0,
  round_number INTEGER NOT NULL DEFAULT 0,
  order_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS reverse_rounds (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  speaker_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  imitator_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  phrase_id INTEGER NOT NULL REFERENCES reverse_phrases(id),
  phase TEXT NOT NULL DEFAULT 'recording_original',
  options_json TEXT NOT NULL DEFAULT '[]',
  correct_index INTEGER NOT NULL DEFAULT 0,
  original_file TEXT,
  reversed_file TEXT,
  imitation_file TEXT,
  imitation_back_file TEXT,
  chunks_json TEXT NOT NULL DEFAULT '[]',
  original_done INTEGER NOT NULL DEFAULT 0,
  imitation_done INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Фраза записывается и повторяется двумя половинами. Здесь лежат
-- отдельные куски; склеенные целиком записи — в reverse_rounds.
CREATE TABLE IF NOT EXISTS reverse_chunks (
  id TEXT PRIMARY KEY,
  round_id TEXT NOT NULL REFERENCES reverse_rounds(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  idx INTEGER NOT NULL,
  file TEXT NOT NULL,
  reversed_file TEXT NOT NULL,
  UNIQUE(round_id, kind, idx)
);

CREATE TABLE IF NOT EXISTS reverse_answers (
  id TEXT PRIMARY KEY,
  round_id TEXT NOT NULL REFERENCES reverse_rounds(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  option_index INTEGER NOT NULL,
  UNIQUE(round_id, player_id)
);

-- Режим «свои фразы»: голоса за то, чтобы засчитать отгадку (1 — за, 0 — против).
CREATE TABLE IF NOT EXISTS reverse_votes (
  id TEXT PRIMARY KEY,
  round_id TEXT NOT NULL REFERENCES reverse_rounds(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
  vote INTEGER NOT NULL,
  UNIQUE(round_id, player_id)
);

CREATE INDEX IF NOT EXISTS idx_reverse_rounds_room ON reverse_rounds(room_id, round_number);
CREATE INDEX IF NOT EXISTS idx_reverse_answers_round ON reverse_answers(round_id);

-- Шляпа (слова в шляпе, команды, три раунда)

CREATE TABLE IF NOT EXISTS hat_state (
  room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
  -- writing -> teams -> round_intro -> turn_ready -> turn_running -> (turn_ready | round_result) -> ...
  phase TEXT NOT NULL DEFAULT 'writing',
  round_number INTEGER NOT NULL DEFAULT 0,
  turn_number INTEGER NOT NULL DEFAULT 0,
  current_team INTEGER NOT NULL DEFAULT 0,
  explainer_id TEXT,
  guesser_id TEXT,
  current_word_id TEXT,
  turn_started_at REAL,
  last_turn_json TEXT
);

-- Every word anybody wrote. Whether it is in the hat is per round: all words go
-- back into the hat when a round starts.
CREATE TABLE IF NOT EXISTS hat_words (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  author_id TEXT NOT NULL,
  text TEXT NOT NULL,
  -- hat | guessed | held (set aside in round 1, awaiting the host) | banned (out of the game)
  state TEXT NOT NULL DEFAULT 'hat',
  review TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS hat_teams (
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  team_idx INTEGER NOT NULL,
  turns_played INTEGER NOT NULL DEFAULT 0,
  name TEXT,
  PRIMARY KEY (room_id, team_idx)
);

CREATE TABLE IF NOT EXISTS hat_members (
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  player_id TEXT NOT NULL,
  team_idx INTEGER NOT NULL,
  order_idx INTEGER NOT NULL,
  PRIMARY KEY (room_id, player_id)
);

-- What happened with each word in each turn: points are +1 / -1.
CREATE TABLE IF NOT EXISTS hat_events (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  turn_number INTEGER NOT NULL,
  team_idx INTEGER NOT NULL,
  explainer_id TEXT,
  word_id TEXT,
  kind TEXT NOT NULL,            -- guessed | skipped | violation
  points INTEGER NOT NULL,
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Votes of the other teams that the word was explained with a violation.
CREATE TABLE IF NOT EXISTS hat_votes (
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  turn_number INTEGER NOT NULL,
  word_id TEXT NOT NULL,
  player_id TEXT NOT NULL,
  PRIMARY KEY (room_id, turn_number, word_id, player_id)
);

CREATE INDEX IF NOT EXISTS idx_hat_words_room ON hat_words(room_id);
CREATE INDEX IF NOT EXISTS idx_hat_events_room ON hat_events(room_id);

-- Миражи (ассоциации по картинкам)

-- The deck of pictures. Only 'active' cards are ever dealt; new ones wait in
-- 'review' until somebody has looked at them in the admin panel.
CREATE TABLE IF NOT EXISTS mirage_cards (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  file TEXT NOT NULL UNIQUE,       -- path under cards/, e.g. test/test_01.svg
  status TEXT NOT NULL DEFAULT 'review',   -- review | active | rejected
  source TEXT,                      -- test | ai | free
  prompt TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS mirage_state (
  room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
  -- lobby -> clue -> pick -> vote -> result -> (clue ... | finished)
  phase TEXT NOT NULL DEFAULT 'lobby',
  one_room INTEGER NOT NULL DEFAULT 0,   -- everybody sits together: the clue is said aloud
  round_number INTEGER NOT NULL DEFAULT 0,
  storyteller_id TEXT,
  clue_text TEXT,
  clue_audio TEXT,
  target_card_id INTEGER,
  result_json TEXT,
  game_over INTEGER NOT NULL DEFAULT 0
);

-- Where every card of this game is right now. pos: draw order in the deck,
-- or the numbered place on the table.
CREATE TABLE IF NOT EXISTS mirage_deck (
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  card_id INTEGER NOT NULL,
  state TEXT NOT NULL,             -- deck | hand | table | discard
  player_id TEXT,                  -- holder (hand) or owner (table)
  pos INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (room_id, card_id)
);

CREATE TABLE IF NOT EXISTS mirage_votes (
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  voter_id TEXT NOT NULL,
  card_id INTEGER NOT NULL,
  PRIMARY KEY (room_id, round_number, voter_id)
);

CREATE INDEX IF NOT EXISTS idx_mirage_deck_room ON mirage_deck(room_id, state);
