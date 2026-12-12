import os
import sqlite3
from pathlib import Path
from flask import g

try:
    import psycopg2
    import psycopg2.extras
except ImportError:  # pragma: no cover - optional when running SQLite-only locally
    psycopg2 = None


DEFAULT_ACHIEVEMENTS = [
    (
        "first_workout",
        "First Blood",
        "Complete and log your first workout session.",
        "⚔",
        "milestone",
        "total_workouts",
        1,
        100,
    ),
    (
        "workouts_5",
        "Iron Habit",
        "Complete 5 total workout sessions.",
        "🔥",
        "milestone",
        "total_workouts",
        5,
        200,
    ),
    (
        "workouts_10",
        "Relentless Ten",
        "Complete 10 total workout sessions.",
        "⚡",
        "milestone",
        "total_workouts",
        10,
        350,
    ),
    (
        "workouts_50",
        "Fifty Strong",
        "Complete 50 total workout sessions.",
        "👑",
        "milestone",
        "total_workouts",
        50,
        1000,
    ),
    (
        "streak_7",
        "7-Day Consistency",
        "Train for 7 consecutive calendar days.",
        "◈",
        "consistency",
        "best_streak",
        7,
        400,
    ),
    (
        "first_pr",
        "Limit Breaker",
        "Set your first Personal Record on any exercise.",
        "✦",
        "strength",
        "total_prs",
        1,
        150,
    ),
    (
        "cardio_milestone",
        "Cardio Milestone",
        "Accumulate 25 km of total cardio distance.",
        "◎",
        "cardio",
        "total_cardio_km",
        25,
        300,
    ),
    (
        "strength_milestone",
        "Strength Milestone",
        "Lift 25,000 kg in total training volume.",
        "⬡",
        "strength",
        "total_volume_kg",
        25000,
        400,
    ),
    (
        "bodyweight_specialist",
        "Bodyweight Specialist",
        "Log 500 total repetitions in bodyweight training.",
        "▲",
        "bodyweight",
        "bodyweight_reps",
        500,
        250,
    ),
    (
        "iron_titan_100k",
        "Iron Titan",
        "Lift 100,000 kg in lifetime training volume.",
        "★",
        "strength",
        "total_volume_kg",
        100000,
        800,
    ),
]

# Five progressive tiers in each track: 125 additional achievements across 25 categories.
# Metrics are derived from verified workout, set, PR, and XP records in main.py.
ACHIEVEMENT_TRACKS = [
    ("session_milestones", "sessions", "Quest Veteran", "Complete", "⚔", "total_workouts", [3, 10, 25, 50, 100], "workouts"),
    ("consistency", "consistency", "Consistency Keeper", "Build a best streak of", "◈", "best_streak", [3, 7, 14, 30, 60], "days"),
    ("streak_mastery", "current_streak", "Streak Guardian", "Maintain a current streak of", "🔥", "current_streak", [3, 5, 7, 14, 30], "days"),
    ("strength_volume", "volume", "Iron Ledger", "Accumulate", "⬡", "total_volume_kg", [5000, 25000, 50000, 100000, 250000], "kg total volume"),
    ("cardio_distance", "distance", "Road Conqueror", "Accumulate", "◎", "total_cardio_km", [5, 25, 50, 100, 250], "km"),
    ("bodyweight", "bodyweight", "Bodyweight Forge", "Log", "▲", "bodyweight_reps", [100, 500, 1000, 2500, 5000], "bodyweight reps"),
    ("personal_records", "prs", "Limit Breaker", "Set", "✦", "total_prs", [1, 5, 10, 25, 50], "personal records"),
    ("sets", "sets", "Set Architect", "Complete", "▦", "total_sets", [25, 100, 250, 500, 1000], "sets"),
    ("repetitions", "reps", "Rep Machine", "Complete", "↻", "total_reps", [100, 500, 1000, 5000, 10000], "reps"),
    ("training_time", "time", "Time Forged", "Train for", "◷", "total_duration_min", [120, 600, 1500, 3000, 6000], "minutes"),
    ("exercise_variety", "variety", "Movement Explorer", "Log", "✧", "unique_exercises", [3, 5, 10, 20, 40], "unique exercises"),
    ("gym_sessions", "gym", "Iron Room Regular", "Complete", "🏋", "gym_workouts", [5, 20, 50, 100, 250], "gym workouts"),
    ("calisthenics", "calisthenics", "Calisthenics Climber", "Complete", "🤸", "bodyweight_workouts", [3, 10, 25, 50, 100], "bodyweight workouts"),
    ("cardio_sessions", "cardio_sessions", "Endurance Engine", "Complete", "🏃", "cardio_workouts", [3, 10, 25, 50, 100], "cardio workouts"),
    ("training_days", "training_days", "Calendar Conqueror", "Train on", "📅", "unique_training_days", [3, 10, 30, 75, 150], "different days"),
    ("exercise_logs", "exercise_logs", "Exercise Collector", "Log", "📚", "total_exercise_entries", [10, 50, 100, 250, 500], "exercise entries"),
    ("weighted_sets", "weighted_sets", "Load Bearer", "Complete", "⚖", "weighted_sets", [10, 50, 100, 250, 500], "weighted sets"),
    ("single_session_volume", "session_volume", "Volume Burst", "Reach", "💥", "max_workout_volume", [500, 1500, 3000, 5000, 10000], "kg in one workout"),
    ("long_sessions", "long_sessions", "Long Haul", "Complete a workout lasting", "⌛", "max_workout_duration", [20, 30, 45, 60, 90], "minutes"),
    ("set_density", "session_sets", "Set Storm", "Complete", "🌪", "max_workout_sets", [5, 10, 15, 20, 30], "sets in one workout"),
    ("rep_density", "session_reps", "Rep Storm", "Complete", "🔁", "max_workout_reps", [25, 50, 100, 150, 200], "reps in one workout"),
    ("distance_sessions", "session_distance", "Distance Breaker", "Cover", "🛣", "max_workout_distance_km", [1, 3, 5, 10, 21.1], "km in one cardio workout"),
    ("lift_milestones", "lift_milestones", "Weight Class", "Log a set with", "🏆", "max_exercise_weight", [10, 20, 40, 60, 100], "kg on one set"),
    ("rep_records", "rep_records", "Rep Specialist", "Complete", "🎯", "max_exercise_reps", [10, 20, 30, 50, 100], "reps in one set"),
    ("xp_progression", "xp_progression", "XP Hunter", "Earn", "⭐", "total_non_achievement_xp", [500, 2500, 5000, 10000, 25000], "XP from workouts, PRs, and quests"),
]

_ACHIEVEMENT_TIER_NAMES = ("Rookie", "Adept", "Veteran", "Elite", "Mythic")
_ACHIEVEMENT_TIER_XP = (40, 60, 90, 130, 180)
for _category, _slug, _name, _verb, _icon, _metric, _targets, _unit in ACHIEVEMENT_TRACKS:
    for _tier_index, _target in enumerate(_targets):
        DEFAULT_ACHIEVEMENTS.append((
            f"{_slug}_{_tier_index + 1}",
            f"{_name} · {_ACHIEVEMENT_TIER_NAMES[_tier_index]}",
            f"{_verb} {_target:g} {_unit}.",
            _icon,
            _category,
            _metric,
            _target,
            _ACHIEVEMENT_TIER_XP[_tier_index],
        ))


DEFAULT_CHALLENGES = [
    (
        "daily_session",
        "Daily Session",
        "Complete at least 1 workout today.",
        "daily",
        "workouts",
        1,
        75,
    ),
    (
        "daily_volume_2500",
        "Daily Iron Push",
        "Lift 2,500 kg of total volume today.",
        "daily",
        "volume_kg",
        2500,
        100,
    ),
    (
        "daily_cardio_3k",
        "Daily Cardio Burn",
        "Log 3 km of cardio distance today.",
        "daily",
        "cardio_km",
        3,
        90,
    ),
    (
        "weekly_4_workouts",
        "Weekly Iron Discipline",
        "Complete 4 workouts this week.",
        "weekly",
        "workouts",
        4,
        250,
    ),
    (
        "weekly_400_reps",
        "Weekly Rep Grinder",
        "Complete 400 total repetitions this week.",
        "weekly",
        "reps",
        400,
        225,
    ),
    (
        "weekly_15k_cardio",
        "Weekly Endurance Run",
        "Cover 15 km of cardio distance this week.",
        "weekly",
        "cardio_km",
        15,
        250,
    ),
]


def _translate_qmarks(sql: str) -> str:
    """Convert SQLite '?' parameter placeholders to PostgreSQL '%s' outside string literals."""
    out = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class DBConnection:
    """Unified database adapter supporting PostgreSQL (preferred on Render) and SQLite."""

    def __init__(self, backend: str, raw_conn):
        self.backend = backend  # "postgres" or "sqlite"
        self._conn = raw_conn

    def execute(self, sql: str, params=()):
        if self.backend == "postgres":
            pg_sql = _translate_qmarks(sql)
            cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(pg_sql, params)
            return cur
        return self._conn.execute(sql, params)

    def insert_and_get_id(self, sql: str, params=()) -> int:
        if self.backend == "postgres":
            pg_sql = _translate_qmarks(sql).rstrip().rstrip(";") + " RETURNING id"
            cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(pg_sql, params)
            row = cur.fetchone()
            return int(row["id"])
        cur = self._conn.execute(sql, params)
        return int(cur.lastrowid)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_database_backend() -> tuple[str, str]:
    """
    Returns (backend, location_label).
    Priority:
      1. DATABASE_URL -> PostgreSQL (recommended for Render permanent storage)
      2. DATABASE_PATH -> SQLite at configured path (requires Persistent Disk on Render)
      3. Local default -> SQLite at instance/repquest.db (blocked on Render unless explicitly allowed)
    """
    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    if database_url:
        if database_url.startswith("postgres://"):
            database_url = "postgresql://" + database_url[len("postgres://"):]
        return "postgres", database_url

    explicit_sqlite = (os.environ.get("DATABASE_PATH") or "").strip()
    if os.environ.get("RENDER") and not explicit_sqlite:
        if os.environ.get("ALLOW_EPHEMERAL_SQLITE", "false").lower() != "true":
            raise RuntimeError(
                "Permanent database storage is not configured for Render! "
                "Attach a Render PostgreSQL database and set DATABASE_URL (recommended), "
                "or attach a Render Persistent Disk and set DATABASE_PATH=/var/data/repquest.db. "
                "This prevents user accounts and workouts from resetting on restarts/deployments."
            )

    sqlite_path = explicit_sqlite or "instance/repquest.db"
    return "sqlite", sqlite_path


def get_db() -> DBConnection:
    if "db" not in g:
        backend, location = get_database_backend()
        if backend == "postgres":
            if psycopg2 is None:
                raise RuntimeError(
                    "DATABASE_URL is set to PostgreSQL, but psycopg2-binary is not installed. "
                    "Install dependencies via: pip install -r requirements.txt"
                )
            raw = psycopg2.connect(location, connect_timeout=15)
            g.db = DBConnection("postgres", raw)
        else:
            db_path = Path(location)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            raw = sqlite3.connect(str(db_path), timeout=15)
            raw.row_factory = sqlite3.Row
            raw.execute("PRAGMA foreign_keys = ON")
            raw.execute("PRAGMA journal_mode = WAL")
            raw.execute("PRAGMA busy_timeout = 15000")
            g.db = DBConnection("sqlite", raw)
    return g.db


def close_db():
    db = g.pop("db", None)
    if db is not None:
        db.close()


SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY,
    fitness_goal TEXT NOT NULL DEFAULT 'general_fitness',
    experience_level TEXT NOT NULL DEFAULT 'beginner',
    preferred_unit TEXT NOT NULL DEFAULT 'kg',
    weekly_target_days INTEGER NOT NULL DEFAULT 4,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('gym', 'bodyweight', 'cardio')),
    workout_date TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL DEFAULT 0 CHECK(duration_minutes >= 0),
    total_volume REAL NOT NULL DEFAULT 0 CHECK(total_volume >= 0),
    total_sets INTEGER NOT NULL DEFAULT 0 CHECK(total_sets >= 0),
    total_reps INTEGER NOT NULL DEFAULT 0 CHECK(total_reps >= 0),
    total_distance_km REAL NOT NULL DEFAULT 0 CHECK(total_distance_km >= 0),
    notes TEXT NOT NULL DEFAULT '',
    submission_token TEXT,
    xp_awarded INTEGER NOT NULL DEFAULT 0 CHECK(xp_awarded >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    UNIQUE(user_id, submission_token)
);

CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workout_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('gym', 'bodyweight', 'cardio')),
    rest_seconds INTEGER NOT NULL DEFAULT 60 CHECK(rest_seconds >= 0),
    notes TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (workout_id) REFERENCES workouts(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS workout_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise_id INTEGER NOT NULL,
    workout_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    set_number INTEGER NOT NULL DEFAULT 1,
    reps INTEGER NOT NULL DEFAULT 0 CHECK(reps >= 0),
    weight_kg REAL NOT NULL DEFAULT 0 CHECK(weight_kg >= 0),
    distance_km REAL NOT NULL DEFAULT 0 CHECK(distance_km >= 0),
    duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK(duration_seconds >= 0),
    rest_seconds INTEGER NOT NULL DEFAULT 60 CHECK(rest_seconds >= 0),
    volume REAL NOT NULL DEFAULT 0 CHECK(volume >= 0),
    FOREIGN KEY (exercise_id) REFERENCES exercises(id) ON DELETE CASCADE,
    FOREIGN KEY (workout_id) REFERENCES workouts(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS xp_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('workout', 'achievement', 'challenge', 'pr', 'streak')),
    source_key TEXT NOT NULL,
    xp_amount INTEGER NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    UNIQUE(user_id, source_type, source_key)
);

CREATE TABLE IF NOT EXISTS achievements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    icon TEXT NOT NULL DEFAULT '✦',
    category TEXT NOT NULL DEFAULT 'milestone',
    metric TEXT NOT NULL,
    target_value REAL NOT NULL,
    xp_reward INTEGER NOT NULL DEFAULT 100
);

CREATE TABLE IF NOT EXISTS user_achievements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    achievement_id INTEGER NOT NULL,
    unlocked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (achievement_id) REFERENCES achievements(id) ON DELETE CASCADE,
    UNIQUE(user_id, achievement_id)
);

CREATE TABLE IF NOT EXISTS challenges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    code TEXT UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    challenge_type TEXT NOT NULL CHECK(challenge_type IN ('daily', 'weekly', 'custom')),
    metric TEXT NOT NULL CHECK(metric IN ('workouts', 'volume_kg', 'cardio_km', 'reps', 'duration_min')),
    target_value REAL NOT NULL CHECK(target_value > 0),
    xp_reward INTEGER NOT NULL DEFAULT 100 CHECK(xp_reward >= 0),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS challenge_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    challenge_id INTEGER NOT NULL,
    period_key TEXT NOT NULL,
    current_value REAL NOT NULL DEFAULT 0,
    target_value REAL NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT,
    xp_awarded INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (challenge_id) REFERENCES challenges(id) ON DELETE CASCADE,
    UNIQUE(user_id, challenge_id, period_key)
);

CREATE TABLE IF NOT EXISTS personal_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    exercise_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('gym', 'bodyweight', 'cardio')),
    record_type TEXT NOT NULL CHECK(record_type IN ('max_weight', 'max_reps', 'max_distance', 'max_volume')),
    record_value REAL NOT NULL,
    unit TEXT NOT NULL,
    workout_id INTEGER,
    achieved_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (workout_id) REFERENCES workouts(id) ON DELETE SET NULL,
    UNIQUE(user_id, normalized_name, record_type)
);

CREATE TABLE IF NOT EXISTS ai_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    workout_preview_json TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_workouts_user_date ON workouts(user_id, workout_date DESC);
CREATE INDEX IF NOT EXISTS idx_workouts_user_category ON workouts(user_id, category);
CREATE INDEX IF NOT EXISTS idx_exercises_workout ON exercises(workout_id);
CREATE INDEX IF NOT EXISTS idx_exercises_user_norm ON exercises(user_id, normalized_name);
CREATE INDEX IF NOT EXISTS idx_sets_exercise ON workout_sets(exercise_id);
CREATE INDEX IF NOT EXISTS idx_sets_workout ON workout_sets(workout_id);
CREATE INDEX IF NOT EXISTS idx_xp_user_created ON xp_transactions(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_ach_user ON user_achievements(user_id);
CREATE INDEX IF NOT EXISTS idx_challenges_user ON challenges(user_id, challenge_type);
CREATE INDEX IF NOT EXISTS idx_challenge_prog_user ON challenge_progress(user_id, period_key);
CREATE INDEX IF NOT EXISTS idx_pr_user_norm ON personal_records(user_id, normalized_name);
CREATE INDEX IF NOT EXISTS idx_ai_messages_user ON ai_messages(user_id, id DESC);
"""

POSTGRES_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        username TEXT NOT NULL,
        email TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower ON users(LOWER(username))",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users(LOWER(email))",
    """
    CREATE TABLE IF NOT EXISTS user_preferences (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        fitness_goal TEXT NOT NULL DEFAULT 'general_fitness',
        experience_level TEXT NOT NULL DEFAULT 'beginner',
        preferred_unit TEXT NOT NULL DEFAULT 'kg',
        weekly_target_days INTEGER NOT NULL DEFAULT 4,
        notes TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workouts (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN ('gym', 'bodyweight', 'cardio')),
        workout_date TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL DEFAULT 0 CHECK(duration_minutes >= 0),
        total_volume DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK(total_volume >= 0),
        total_sets INTEGER NOT NULL DEFAULT 0 CHECK(total_sets >= 0),
        total_reps INTEGER NOT NULL DEFAULT 0 CHECK(total_reps >= 0),
        total_distance_km DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK(total_distance_km >= 0),
        notes TEXT NOT NULL DEFAULT '',
        submission_token TEXT,
        xp_awarded INTEGER NOT NULL DEFAULT 0 CHECK(xp_awarded >= 0),
        created_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
        updated_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
        UNIQUE(user_id, submission_token)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS exercises (
        id SERIAL PRIMARY KEY,
        workout_id INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        normalized_name TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN ('gym', 'bodyweight', 'cardio')),
        rest_seconds INTEGER NOT NULL DEFAULT 60 CHECK(rest_seconds >= 0),
        notes TEXT NOT NULL DEFAULT '',
        position INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workout_sets (
        id SERIAL PRIMARY KEY,
        exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
        workout_id INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        set_number INTEGER NOT NULL DEFAULT 1,
        reps INTEGER NOT NULL DEFAULT 0 CHECK(reps >= 0),
        weight_kg DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK(weight_kg >= 0),
        distance_km DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK(distance_km >= 0),
        duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK(duration_seconds >= 0),
        rest_seconds INTEGER NOT NULL DEFAULT 60 CHECK(rest_seconds >= 0),
        volume DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK(volume >= 0)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS xp_transactions (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_type TEXT NOT NULL CHECK(source_type IN ('workout', 'achievement', 'challenge', 'pr', 'streak')),
        source_key TEXT NOT NULL,
        xp_amount INTEGER NOT NULL,
        description TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
        UNIQUE(user_id, source_type, source_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS achievements (
        id SERIAL PRIMARY KEY,
        code TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        icon TEXT NOT NULL DEFAULT '✦',
        category TEXT NOT NULL DEFAULT 'milestone',
        metric TEXT NOT NULL,
        target_value DOUBLE PRECISION NOT NULL,
        xp_reward INTEGER NOT NULL DEFAULT 100
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_achievements (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        achievement_id INTEGER NOT NULL REFERENCES achievements(id) ON DELETE CASCADE,
        unlocked_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
        UNIQUE(user_id, achievement_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS challenges (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        code TEXT UNIQUE,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        challenge_type TEXT NOT NULL CHECK(challenge_type IN ('daily', 'weekly', 'custom')),
        metric TEXT NOT NULL CHECK(metric IN ('workouts', 'volume_kg', 'cardio_km', 'reps', 'duration_min')),
        target_value DOUBLE PRECISION NOT NULL CHECK(target_value > 0),
        xp_reward INTEGER NOT NULL DEFAULT 100 CHECK(xp_reward >= 0),
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS challenge_progress (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        challenge_id INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
        period_key TEXT NOT NULL,
        current_value DOUBLE PRECISION NOT NULL DEFAULT 0,
        target_value DOUBLE PRECISION NOT NULL,
        completed INTEGER NOT NULL DEFAULT 0,
        completed_at TEXT,
        xp_awarded INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
        UNIQUE(user_id, challenge_id, period_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS personal_records (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        exercise_name TEXT NOT NULL,
        normalized_name TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN ('gym', 'bodyweight', 'cardio')),
        record_type TEXT NOT NULL CHECK(record_type IN ('max_weight', 'max_reps', 'max_distance', 'max_volume')),
        record_value DOUBLE PRECISION NOT NULL,
        unit TEXT NOT NULL,
        workout_id INTEGER REFERENCES workouts(id) ON DELETE SET NULL,
        achieved_at TEXT NOT NULL,
        UNIQUE(user_id, normalized_name, record_type)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_messages (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        workout_preview_json TEXT,
        created_at TEXT NOT NULL DEFAULT to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_workouts_user_date ON workouts(user_id, workout_date DESC)",
    "CREATE INDEX IF NOT EXISTS idx_workouts_user_category ON workouts(user_id, category)",
    "CREATE INDEX IF NOT EXISTS idx_exercises_workout ON exercises(workout_id)",
    "CREATE INDEX IF NOT EXISTS idx_exercises_user_norm ON exercises(user_id, normalized_name)",
    "CREATE INDEX IF NOT EXISTS idx_sets_exercise ON workout_sets(exercise_id)",
    "CREATE INDEX IF NOT EXISTS idx_sets_workout ON workout_sets(workout_id)",
    "CREATE INDEX IF NOT EXISTS idx_xp_user_created ON xp_transactions(user_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_user_ach_user ON user_achievements(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_challenges_user ON challenges(user_id, challenge_type)",
    "CREATE INDEX IF NOT EXISTS idx_challenge_prog_user ON challenge_progress(user_id, period_key)",
    "CREATE INDEX IF NOT EXISTS idx_pr_user_norm ON personal_records(user_id, normalized_name)",
    "CREATE INDEX IF NOT EXISTS idx_ai_messages_user ON ai_messages(user_id, id DESC)",
]


def init_db():
    db = get_db()
    if db.backend == "postgres":
        for stmt in POSTGRES_STATEMENTS:
            db.execute(stmt)
        for ach in DEFAULT_ACHIEVEMENTS:
            db.execute(
                """
                INSERT INTO achievements
                    (code, title, description, icon, category, metric, target_value, xp_reward)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (code) DO NOTHING
                """,
                ach,
            )
        for ch in DEFAULT_CHALLENGES:
            db.execute(
                """
                INSERT INTO challenges
                    (user_id, code, title, description, challenge_type, metric, target_value, xp_reward, is_active)
                VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT (code) DO NOTHING
                """,
                ch,
            )
    else:
        db._conn.executescript(SQLITE_SCHEMA)
        for ach in DEFAULT_ACHIEVEMENTS:
            db.execute(
                """
                INSERT OR IGNORE INTO achievements
                    (code, title, description, icon, category, metric, target_value, xp_reward)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ach,
            )
        for ch in DEFAULT_CHALLENGES:
            db.execute(
                """
                INSERT OR IGNORE INTO challenges
                    (user_id, code, title, description, challenge_type, metric, target_value, xp_reward, is_active)
                VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                ch,
            )
    db.commit()
