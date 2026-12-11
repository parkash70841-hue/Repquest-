import os
import sqlite3
from pathlib import Path
from flask import g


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


def _database_path():
    path = os.environ.get("DATABASE_PATH", "instance/repquest.db")
    return Path(path)


def get_db():
    if "db" not in g:
        db_path = _database_path()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(str(db_path), timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA journal_mode = WAL")
        g.db.execute("PRAGMA busy_timeout = 15000")
    return g.db


def close_db():
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            email TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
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
        """
    )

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
