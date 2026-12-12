import json
import logging
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from mimetypes import guess_type

import requests
from flask import Flask, Response, abort, flash, jsonify, redirect, request, url_for
from flask.templating import render_template
from flask_login import (
    LoginManager, UserMixin, current_user, login_required,
    login_user, logout_user,
)
from flask_wtf.csrf import CSRFError, CSRFProtect
from jinja2 import DictLoader
from markupsafe import escape
from werkzeug.security import check_password_hash, generate_password_hash

from database import close_db, get_database_backend, get_db, init_db

VALID_CATEGORIES = ("gym", "bodyweight", "cardio")
VALID_METRICS = ("workouts", "volume_kg", "cardio_km", "reps", "duration_min")
VALID_GOALS = ("strength", "hypertrophy", "fat_loss", "endurance", "general_fitness")
VALID_LEVELS = ("beginner", "intermediate", "advanced")
METRIC_UNITS = {
    "workouts": "workouts",
    "volume_kg": "kg",
    "cardio_km": "km",
    "reps": "reps",
    "duration_min": "min",
}

RANKS = [
    (30, "APEX LEGEND"),
    (20, "TITAN"),
    (15, "WARLORD"),
    (10, "IRONBORN"),
    (6, "VANGUARD"),
    (3, "CHALLENGER"),
    (1, "INITIATE"),
]

BODYWEIGHT_KEYWORDS = (
    "push-up", "pushup", "push up", "pull-up", "pullup", "pull up",
    "chin-up", "chinup", "chin up", "dip", "dips", "plank", "burpee",
    "crunch", "sit-up", "situp", "lunge", "air squat", "bodyweight squat",
    "muscle-up", "jumping jack", "mountain climber",
)
CARDIO_KEYWORDS = (
    "run", "running", "jog", "jogging", "sprint", "cycling", "bike", "biking",
    "treadmill", "swim", "swimming", "walk", "walking", "rowing machine",
    "elliptical", "stairmaster", "jump rope", "skipping", "cardio",
)

# In-memory per-user sliding window rate limiter for AI Senpai (15 req / 10 min)
_AI_RATE_WINDOW_SEC = 600
_AI_RATE_MAX_REQ = 15
_ai_rate_buckets: dict[str, deque] = defaultdict(deque)
_http_session = requests.Session()

# RepQuest is intentionally packaged into three source files:
# main.py (routes + AI-first workout parser + RPG engine + embedded UI/PWA),
# database.py (PostgreSQL + SQLite persistent adapter), requirements.txt.
TEMPLATES = {'base.html': '<!doctype html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n  <meta name="theme-color" content="#050508">\n  <meta name="description" content="AI-first fitness RPG. Train, earn XP and level up with RepQuest.">\n  <link rel="preconnect" href="https://fonts.googleapis.com">\n  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@700;800;900&family=Inter:wght@400;500;600;700;800&display=swap">\n  <link rel="manifest" href="{{ url_for(\'static\', filename=\'manifest.json\') }}">\n  <link rel="icon" href="{{ url_for(\'static\', filename=\'icons/icon-192.svg\') }}" type="image/svg+xml">\n  <link rel="apple-touch-icon" href="{{ url_for(\'static\', filename=\'icons/icon-192.svg\') }}">\n  <link rel="stylesheet" href="{{ url_for(\'static\', filename=\'css/style.css\') }}">\n  <title>{% block title %}RepQuest{% endblock %}</title>\n</head>\n<body>\n  <div class="bg-grid" aria-hidden="true"></div>\n  <div class="ambient ambient-one" aria-hidden="true"></div>\n  <div class="ambient ambient-two" aria-hidden="true"></div>\n\n  <header class="topbar">\n    <a class="brand" href="{{ url_for(\'dashboard\') if current_user.is_authenticated else url_for(\'index\') }}">\n      <span class="brand-mark">R</span>\n      <span>REP<span class="accent">QUEST</span></span>\n    </a>\n    {% if current_user.is_authenticated %}\n      <nav class="desktop-nav" aria-label="Main navigation">\n        <a class="nav-link {{ \'active\' if active_nav == \'dashboard\' else \'\' }}" href="{{ url_for(\'dashboard\') }}">AI Hub</a>\n        <a class="nav-link {{ \'active\' if active_nav == \'workouts\' else \'\' }}" href="{{ url_for(\'workouts\') }}">Workouts</a>\n        <a class="nav-link {{ \'active\' if active_nav == \'stats\' else \'\' }}" href="{{ url_for(\'stats\') }}">Stats</a>\n        <a class="nav-link {{ \'active\' if active_nav == \'challenges\' else \'\' }}" href="{{ url_for(\'challenges\') }}">Quests</a>\n        <a class="nav-link {{ \'active\' if active_nav == \'achievements\' else \'\' }}" href="{{ url_for(\'achievements\') }}">Badges</a>\n        <a class="nav-link {{ \'active\' if active_nav == \'senpai\' else \'\' }}" href="{{ url_for(\'senpai\') }}">AI Senpai</a>\n      </nav>\n      <div class="top-user">\n        <span class="user-pill"><span class="online-dot"></span><span>{{ current_user.username }}</span></span>\n        <form method="post" action="{{ url_for(\'logout\') }}" class="logout-form">\n          <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n          <button class="text-button" type="submit">Sign out</button>\n        </form>\n      </div>\n    {% else %}\n      <div class="top-user">\n        <a class="text-button" href="{{ url_for(\'login\') }}">Sign in</a>\n        <a class="button sm primary" href="{{ url_for(\'register\') }}">Start Quest</a>\n      </div>\n    {% endif %}\n  </header>\n\n  <main class="page">\n    {% with messages = get_flashed_messages(with_categories=true) %}\n      {% if messages %}\n        <div class="flash-stack">\n          {% for category, message in messages %}\n            <div class="flash {{ category }}">{{ message }}</div>\n          {% endfor %}\n        </div>\n      {% endif %}\n    {% endwith %}\n    {% block content %}{% endblock %}\n  </main>\n\n  <footer class="footer">\n    <div>REPQUEST <span>·</span> BUILD YOUR NEXT LEVEL <span>·</span> {{ current_year }}</div>\n    <div class="footer-credit">Built by <a href="https://www.instagram.com/prksh.fitness/" target="_blank" rel="noopener noreferrer" aria-label="prksh.fitness on Instagram">prksh.fitness\n      <svg class="instagram-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="17.5" cy="6.8" r="1.2" fill="currentColor"/></svg>\n    </a></div>\n    <a class="privacy-link" href="{{ url_for(\'privacy\') }}">Preferences, Privacy &amp; Account Controls</a>\n  </footer>\n\n  {% if current_user.is_authenticated %}\n  <nav class="mobile-nav" aria-label="Mobile navigation">\n    <a class="{{ \'active\' if active_nav in (\'dashboard\', \'senpai\') else \'\' }}" href="{{ url_for(\'dashboard\') }}">\n      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M12 2L15 9L22 12L15 15L12 22L9 15L2 12L9 9L12 2Z"/></svg>\n      <span>AI Hub</span>\n    </a>\n    <a class="{{ \'active\' if active_nav == \'workouts\' else \'\' }}" href="{{ url_for(\'workouts\') }}">\n      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M6.5 6.5h11M6.5 17.5h11M4 10v4M20 10v4M8 7v10M16 7v10"/></svg>\n      <span>Workouts</span>\n    </a>\n    <a class="{{ \'active\' if active_nav == \'stats\' else \'\' }}" href="{{ url_for(\'stats\') }}">\n      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>\n      <span>Stats</span>\n    </a>\n    <a class="{{ \'active\' if active_nav == \'challenges\' else \'\' }}" href="{{ url_for(\'challenges\') }}">\n      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><polygon points="12 2 21 7 21 17 12 22 3 17 3 7 12 2"/></svg>\n      <span>Quests</span>\n    </a>\n    <a class="{{ \'active\' if active_nav == \'achievements\' else \'\' }}" href="{{ url_for(\'achievements\') }}">\n      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="8" r="6"/><path d="M8.21 13.89L7 23l5-3 5 3-1.21-9.12"/></svg>\n      <span>Badges</span>\n    </a>\n  </nav>\n  {% endif %}\n\n  <script src="{{ url_for(\'static\', filename=\'js/app.js\') }}" defer></script>\n  {% block scripts %}{% endblock %}\n</body>\n</html>\n', 'landing.html': '{% extends "base.html" %}\n{% block title %}RepQuest — AI-First Fitness RPG{% endblock %}\n{% block content %}\n<section class="hero">\n  <div class="eyebrow"><span class="pulse"></span> AI-FIRST TRAINING · RPG PROGRESSION</div>\n  <h1>FORGE YOUR<br><span class="gradient-text">NEXT LEVEL.</span></h1>\n  <p class="hero-copy">Describe your workout to AI Senpai by text, voice, or optional camera mode. RepQuest structures your sets, tracks PRs, awards server-side XP, and levels up your rank.</p>\n  <div class="hero-actions">\n    <a class="button primary" href="{{ url_for(\'register\') }}">Create Free Account <span>↗</span></a>\n    <a class="button secondary" href="{{ url_for(\'login\') }}">Sign in</a>\n  </div>\n\n  <div class="hero-showcase">\n    <div class="panel-glass showcase-card">\n      <div class="row-between">\n        <span class="eyebrow"><span class="pulse"></span> AI SENPAI LOGGING</span>\n        <span class="chip green">INSTANT PARSER</span>\n      </div>\n      <div class="demo-chat">\n        <div class="demo-bubble u">"Trained back today. Lat pulldown 3 sets of 12 at 40 kg, seated rows 3 sets of 10 at 35 kg."</div>\n        <div class="demo-bubble a"><strong>Structured Preview Ready:</strong> 2 exercises · 6 sets · 2,490 kg volume · Est. <strong>+125 XP</strong>. Confirm to lock in your PRs and daily quest.</div>\n      </div>\n    </div>\n\n    <div class="panel showcase-card">\n      <div class="player-card-top">\n        <span class="eyebrow">PLAYER PROFILE</span>\n        <span class="rank-tag">RANK · INITIATE</span>\n      </div>\n      <div class="player-level-row" style="padding:16px 0">\n        <div class="level-orb"><span>01</span><small>LVL</small></div>\n        <div class="level-info">\n          <h2>THE GRIND STARTS</h2>\n          <p>0 / 500 XP to Level 2</p>\n          <div class="xp-track"><i style="width:12%"></i></div>\n        </div>\n      </div>\n      <div class="preview-bottom">\n        <span>WORKOUTS <b>00</b></span>\n        <span>RECORDS <b>00</b></span>\n        <span>BADGES <b>00</b></span>\n      </div>\n    </div>\n  </div>\n\n  <div class="pillar-grid">\n    <article class="panel pillar-card">\n      <span class="chip">01 · CONVERSATIONAL</span>\n      <h3>TALK TO LOG</h3>\n      <p>Skip tedious forms. Type or speak your session naturally, review the editable preview, and confirm in one tap.</p>\n    </article>\n    <article class="panel pillar-card">\n      <span class="chip">02 · VERIFIED RPG</span>\n      <h3>REAL PROGRESSION</h3>\n      <p>Every XP grant, level-up, daily/weekly quest, streak, and Personal Record is calculated securely server-side.</p>\n    </article>\n    <article class="panel pillar-card">\n      <span class="chip">03 · PERMANENT CLOUD</span>\n      <h3>BUILT TO LAST</h3>\n      <p>Your account, workout ledger, analytics, and AI coaching history persist across devices, restarts, and deployments.</p>\n    </article>\n  </div>\n</section>\n{% endblock %}\n', 'auth.html': '{% extends "base.html" %}\n{% block title %}{{ \'Create account\' if mode == \'register\' else \'Sign in\' }} — RepQuest{% endblock %}\n{% block content %}\n<section class="auth-wrap">\n  <div class="auth-heading">\n    <div class="eyebrow"><span class="pulse"></span> PLAYER ACCESS</div>\n    <h1>{{ \'CREATE YOUR\' if mode == \'register\' else \'WELCOME\' }}<br><span class="gradient-text">{{ \'PROFILE.\' if mode == \'register\' else \'BACK.\' }}</span></h1>\n    <p>{{ \'Start tracking workouts and leveling up with AI Senpai.\' if mode == \'register\' else \'Sign in to resume your streak and training ledger.\' }}</p>\n  </div>\n  <form class="panel-glass auth-form" method="post" autocomplete="on" data-loading="true">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    {% if mode == \'register\' %}\n      <label for="username">Username</label>\n      <input id="username" name="username" type="text" minlength="3" maxlength="24" pattern="[A-Za-z0-9_-]+" placeholder="e.g. iron_om" autocomplete="username" required>\n      <label for="email">Email address</label>\n      <input id="email" name="email" type="email" maxlength="254" placeholder="you@example.com" autocomplete="email" required>\n      <label for="password">Password</label>\n      <input id="password" name="password" type="password" minlength="10" placeholder="At least 10 characters" autocomplete="new-password" required>\n      <button class="button primary full" type="submit">Create Account <span>↗</span></button>\n      <p class="form-switch">Already registered? <a href="{{ url_for(\'login\') }}">Sign in</a></p>\n    {% else %}\n      <label for="identity">Username or email</label>\n      <input id="identity" name="identity" type="text" placeholder="Username or email" autocomplete="username" required>\n      <label for="password">Password</label>\n      <input id="password" name="password" type="password" placeholder="Your password" autocomplete="current-password" required>\n      <button class="button primary full" type="submit">Sign in <span>↗</span></button>\n      <p class="form-switch">New to RepQuest? <a href="{{ url_for(\'register\') }}">Create an account</a></p>\n    {% endif %}\n  </form>\n</section>\n{% endblock %}\n', 'dashboard.html': '{% extends "base.html" %}\n{% block title %}AI Hub — RepQuest{% endblock %}\n{% block content %}\n<section class="dashboard-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> LEVEL {{ profile.level }} · {{ profile.rank }}</div>\n    <h1>READY TO <span class="gradient-text">RISE?</span></h1>\n    <p>Streak: <strong>{{ profile.current_streak }}d</strong> · Weekly consistency: <strong>{{ profile.weekly_active_days }}/7 days</strong> · Storage: <strong>{{ db_backend_label }}</strong></p>\n  </div>\n  <div class="row-between">\n    <span class="rank-tag">{{ profile.total_xp }} XP</span>\n    <a class="button secondary sm" href="{{ url_for(\'new_workout\') }}">+ Manual Log</a>\n  </div>\n</section>\n\n\n<section id="senpai-console" class="panel-glass senpai-console">\n  <div class="senpai-header">\n    <div class="senpai-brand">\n      <div class="senpai-avatar">AI</div>\n      <div>\n        <div class="eyebrow"><span class="pulse"></span> AI-FIRST COMMAND CENTER</div>\n        <h2 class="senpai-title">AI SENPAI</h2>\n      </div>\n    </div>\n    <div class="row-between">\n      {% if ai_configured %}\n        <span class="chip green"><span style="width:6px;height:6px;border-radius:50%;background:#34d399;display:inline-block"></span> AI ONLINE</span>\n      {% else %}\n        <span class="chip gold">WORKOUT PARSER READY · SET AI_API_KEY</span>\n      {% endif %}\n      {% if chat_messages %}\n      <form method="post" action="{{ url_for(\'clear_senpai_chat\') }}" data-confirm="Clear your saved AI Senpai conversation history?">\n        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n        <button class="text-button" type="submit" style="font-size:11px">Clear chat</button>\n      </form>\n      {% endif %}\n    </div>\n  </div>\n\n  <div class="quick-prompts" aria-label="Suggested prompts">\n    <button type="button" class="prompt-chip" data-prompt="I trained back today. Lat pulldown 3 sets of 12 at 40 kg, seated rows 3 sets of 10 at 35 kg.">Log Back Workout</button>\n    <button type="button" class="prompt-chip" data-prompt="Ran 5 km in 28 minutes today.">Log 5K Run</button>\n    <button type="button" class="prompt-chip" data-prompt="Summarize my recent training and consistency.">Summarize Training</button>\n    <button type="button" class="prompt-chip" data-prompt="Suggest my next workout based on my history and goal.">Suggest Routine</button>\n  </div>\n\n  <div id="senpai-chat-box" class="chat-box" role="log" aria-live="polite">\n    {% if chat_messages %}\n      {% for m in chat_messages %}\n        <div class="msg-wrap {{ \'user\' if m[\'role\'] == \'user\' else \'ai\' }}">\n          <span class="msg-meta">{{ \'You\' if m[\'role\'] == \'user\' else \'AI Senpai\' }}</span>\n          {% if m[\'role\'] == \'user\' %}\n            <div class="msg user">{{ m[\'content\'] }}</div>\n          {% else %}\n            <div class="msg ai" data-raw="{{ m[\'content\'] }}">{{ m[\'content\'] }}</div>\n          {% endif %}\n        </div>\n      {% endfor %}\n    {% else %}\n      <div class="msg-wrap ai">\n        <span class="msg-meta">AI Senpai</span>\n        <div class="msg ai">\n          <p>Ready, <strong>{{ current_user.username }}</strong>. Tell me what you trained in plain English—or use Voice or Camera Mode—and I will structure it into a workout preview for you to confirm.</p>\n          <p>You can also ask me to summarize your consistency, explain exercise form, or suggest your next session.</p>\n        </div>\n      </div>\n    {% endif %}\n  </div>\n\n  <form id="senpai-form">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    <div class="composer-shell">\n      <div class="senpai-input-bar">\n        <textarea id="senpai-prompt" rows="1" maxlength="1200" placeholder=\'Tell AI Senpai: "Bench press 4x8 at 70 kg, push-ups 3 sets of 20"\' required></textarea>\n        <button id="senpai-submit" class="button primary sm" type="submit" style="min-height:40px;padding:0 16px">\n          <span>Send</span>\n          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>\n        </button>\n      </div>\n      <div class="tool-btn-row">\n        <div class="row-between">\n          <button type="button" id="senpai-mic-btn" class="button sm secondary">\n            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>\n            <span>Voice</span>\n          </button>\n          <button type="button" id="senpai-cam-toggle" class="button sm secondary">\n            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>\n            <span>Camera</span>\n          </button>\n          <a class="button sm secondary" href="{{ url_for(\'new_workout\') }}">Manual Log</a>\n        </div>\n        <span style="font-size:11px;color:var(--muted)">Goal: <strong style="color:#e4e4ee">{{ prefs[\'fitness_goal\']|replace(\'_\', \' \')|title }}</strong> · <a href="{{ url_for(\'privacy\') }}#preferences" style="color:#ff6b81;text-decoration:none;font-weight:700">Edit</a></span>\n      </div>\n    </div>\n    <div id="senpai-status" class="status-hint" aria-live="polite"></div>\n  </form>\n\n  <div id="workout-preview-drawer" class="preview-drawer" hidden></div>\n\n  <div id="camera-assistant-drawer" class="camera-drawer" hidden>\n    <div class="row-between" style="margin-bottom:8px">\n      <div>\n        <div class="eyebrow">OPTIONAL ON-DEVICE POSE ASSISTANT</div>\n        <h3 style="margin:3px 0 0;font:800 20px var(--font-display)">CAMERA WORKOUT TRACKER</h3>\n      </div>\n      <span class="chip muted">LOCAL BROWSER ONLY</span>\n    </div>\n    <p style="margin:0 0 12px;font-size:12px;color:var(--text-2);line-height:1.55">\n      <strong>Privacy:</strong> Camera video is processed locally on your device using MediaPipe Pose Landmarker. Video is never recorded, stored, or uploaded to RepQuest servers. Camera stops immediately when you exit.\n    </p>\n    <div class="form-grid" style="margin-bottom:8px">\n      <div>\n        <label for="cam-exercise-select">Supported Movement</label>\n        <select id="cam-exercise-select" style="margin-bottom:0">\n          <option value="squat">Bodyweight Squats (hip-knee-ankle)</option>\n          <option value="pushup">Push-ups (shoulder-elbow-wrist)</option>\n          <option value="curl">Bicep Curls (shoulder-elbow-wrist)</option>\n        </select>\n      </div>\n      <div class="row-between" style="align-items:flex-end">\n        <button type="button" id="cam-start-btn" class="button sm primary">Enable Camera</button>\n        <button type="button" id="cam-stop-btn" class="button sm danger" disabled>Stop Camera</button>\n        <button type="button" id="cam-send-preview-btn" class="button sm secondary" disabled>Send to Preview</button>\n      </div>\n    </div>\n    <div class="camera-stage">\n      <video id="cam-video" playsinline muted></video>\n      <canvas id="cam-canvas"></canvas>\n    </div>\n    <div class="camera-hud">\n      <div class="camera-hud-box"><span>Counted Reps</span><strong id="cam-reps-val">0</strong></div>\n      <div class="camera-hud-box"><span>Pose Confidence</span><strong id="cam-conf-val">--</strong></div>\n      <div class="camera-hud-box"><span>Status</span><strong style="font-size:12px;font-family:var(--font-sans);font-weight:600;color:#d6d6e4" id="cam-cue-val">Camera off. Tap Enable Camera to start.</strong></div>\n    </div>\n  </div>\n\n  <div class="disclaimer">\n    <strong>Guidance Notice:</strong> AI Senpai and Camera Assistant provide general fitness guidance only—not medical advice or diagnosis. Always confirm extracted workouts before saving.\n  </div>\n</section>\n\n\n<section class="player-card panel">\n  <div class="player-card-top">\n    <span class="eyebrow">RPG PROGRESSION</span>\n    <span class="status-chip">{{ profile.xp_in_level }} / {{ profile.xp_for_next }} XP TO LVL {{ profile.level + 1 }}</span>\n  </div>\n  <div class="player-level-row">\n    <div class="level-orb"><span>{{ \'%02d\'|format(profile.level) }}</span><small>LVL</small></div>\n    <div class="level-info">\n      <h2>{{ profile.rank }}</h2>\n      <p>Server-side verified XP, streaks, personal records, and quests.</p>\n      <div class="xp-track"><i style="width:{{ profile.xp_percent }}%"></i></div>\n    </div>\n  </div>\n  <div class="player-metrics">\n    <div><strong>{{ profile.total_workouts }}</strong><span>WORKOUTS</span></div>\n    <div><strong>{{ profile.total_prs }}</strong><span>PERSONAL RECORDS</span></div>\n    <div><strong>{{ profile.unlocked_achievements }}/{{ profile.total_achievements }}</strong><span>ACHIEVEMENTS</span></div>\n    <div><strong>{{ \'{:,.0f}\'.format(profile.total_volume) }} kg</strong><span>TOTAL VOLUME</span></div>\n  </div>\n</section>\n\n<div class="feature-grid">\n  <a class="feature-card panel" href="{{ url_for(\'workouts\') }}">\n    <div>\n      <div class="feature-icon-box"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6.5 6.5h11M6.5 17.5h11M4 10v4M20 10v4M8 7v10M16 7v10"/></svg></div>\n      <h3>WORKOUT LOG</h3>\n      <p>Review, edit, or manually log gym, bodyweight, and cardio sessions.</p>\n    </div>\n    <div><span class="chip">{{ profile.total_workouts }} LOGGED</span></div>\n  </a>\n  <a class="feature-card panel" href="{{ url_for(\'stats\') }}">\n    <div>\n      <div class="feature-icon-box"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg></div>\n      <h3>STATISTICS</h3>\n      <p>Lifted volume, weekly &amp; monthly charts, exercise trends, and PRs.</p>\n    </div>\n    <div><span class="chip">{{ profile.total_prs }} PRS</span></div>\n  </a>\n  <a class="feature-card panel" href="{{ url_for(\'challenges\') }}">\n    <div>\n      <div class="feature-icon-box"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 21 7 21 17 12 22 3 17 3 7 12 2"/></svg></div>\n      <h3>CHALLENGES</h3>\n      <p>Daily, weekly, and custom personal quests tracked from your activity.</p>\n    </div>\n    <div><span class="chip">{{ profile.active_challenges_completed }} COMPLETED</span></div>\n  </a>\n  <a class="feature-card panel" href="{{ url_for(\'achievements\') }}">\n    <div>\n      <div class="feature-icon-box"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="6"/><path d="M8.21 13.89L7 23l5-3 5 3-1.21-9.12"/></svg></div>\n      <h3>ACHIEVEMENTS</h3>\n      <p>Milestone badges unlocked automatically from your verified logs.</p>\n    </div>\n    <div><span class="chip">{{ profile.unlocked_achievements }}/{{ profile.total_achievements }} UNLOCKED</span></div>\n  </a>\n</div>\n\n<div class="section-title">\n  <div><span class="eyebrow">RECENT ACTIVITY</span><h2>LATEST WORKOUTS</h2></div>\n  <a class="button sm secondary" href="{{ url_for(\'workouts\') }}">View all</a>\n</div>\n\n{% if recent_workouts %}\n  <div class="stack">\n    {% for w in recent_workouts %}\n      <article class="workout-card panel">\n        <div class="row-between">\n          <h3><a href="{{ url_for(\'workout_detail\', workout_id=w[\'id\']) }}">{{ w[\'title\'] }}</a></h3>\n          <div class="row-between">\n            <span class="chip">{{ w[\'category\'] }}</span>\n            <span class="chip green">+{{ w[\'xp_awarded\'] }} XP</span>\n          </div>\n        </div>\n        <div class="meta-row">\n          <span>{{ w[\'workout_date\']|replace(\'T\', \' \') }}</span>\n          <span>Sets: <strong>{{ w[\'total_sets\'] }}</strong></span>\n          <span>Reps: <strong>{{ w[\'total_reps\'] }}</strong></span>\n          {% if w[\'total_volume\'] > 0 %}<span>Volume: <strong>{{ \'{:,.0f}\'.format(w[\'total_volume\']) }} kg</strong></span>{% endif %}\n          {% if w[\'total_distance_km\'] > 0 %}<span>Distance: <strong>{{ \'%.2f\'|format(w[\'total_distance_km\']) }} km</strong></span>{% endif %}\n        </div>\n      </article>\n    {% endfor %}\n  </div>\n{% else %}\n  <div class="panel empty-state">\n    <div class="eyebrow">NO SESSIONS LOGGED</div>\n    <h3>TELL AI SENPAI ABOUT YOUR FIRST WORKOUT</h3>\n    <p>Type or speak your session above—for example: <em>"Bench press 3 sets of 10 at 60 kg"</em>—and confirm the preview.</p>\n  </div>\n{% endif %}\n\n{% if xp_history %}\n<div class="section-title">\n  <div><span class="eyebrow">PROGRESSION LEDGER</span><h2>RECENT XP REWARDS</h2></div>\n</div>\n<div class="panel table-wrap">\n  <table>\n    <thead><tr><th>Source</th><th>Description</th><th>XP</th><th>Date</th></tr></thead>\n    <tbody>\n      {% for x in xp_history %}\n      <tr>\n        <td><span class="chip">{{ x[\'source_type\'] }}</span></td>\n        <td>{{ x[\'description\'] }}</td>\n        <td><strong style="color:#6ee7b7">+{{ x[\'xp_amount\'] }}</strong></td>\n        <td style="color:var(--muted)">{{ x[\'created_at\'][:16] }}</td>\n      </tr>\n      {% endfor %}\n    </tbody>\n  </table>\n</div>\n{% endif %}\n{% endblock %}\n', 'senpai.html': '{% extends "base.html" %}\n{% block title %}AI Senpai — RepQuest{% endblock %}\n{% block content %}\n<div class="senpai-fullscreen">\n  <section class="page-head">\n    <div>\n      <div class="eyebrow"><span class="pulse"></span> FLAGSHIP AI COACH</div>\n      <h1>AI <span class="gradient-text">SENPAI.</span></h1>\n      <p>Log workouts conversationally, use voice or optional camera mode, and get coaching grounded in your actual history.</p>\n    </div>\n    <a class="button sm secondary" href="{{ url_for(\'dashboard\') }}">← Back to AI Hub</a>\n  </section>\n  \n<section id="senpai-console" class="panel-glass senpai-console">\n  <div class="senpai-header">\n    <div class="senpai-brand">\n      <div class="senpai-avatar">AI</div>\n      <div>\n        <div class="eyebrow"><span class="pulse"></span> AI-FIRST COMMAND CENTER</div>\n        <h2 class="senpai-title">AI SENPAI</h2>\n      </div>\n    </div>\n    <div class="row-between">\n      {% if ai_configured %}\n        <span class="chip green"><span style="width:6px;height:6px;border-radius:50%;background:#34d399;display:inline-block"></span> AI ONLINE</span>\n      {% else %}\n        <span class="chip gold">WORKOUT PARSER READY · SET AI_API_KEY</span>\n      {% endif %}\n      {% if chat_messages %}\n      <form method="post" action="{{ url_for(\'clear_senpai_chat\') }}" data-confirm="Clear your saved AI Senpai conversation history?">\n        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n        <button class="text-button" type="submit" style="font-size:11px">Clear chat</button>\n      </form>\n      {% endif %}\n    </div>\n  </div>\n\n  <div class="quick-prompts" aria-label="Suggested prompts">\n    <button type="button" class="prompt-chip" data-prompt="I trained back today. Lat pulldown 3 sets of 12 at 40 kg, seated rows 3 sets of 10 at 35 kg.">Log Back Workout</button>\n    <button type="button" class="prompt-chip" data-prompt="Ran 5 km in 28 minutes today.">Log 5K Run</button>\n    <button type="button" class="prompt-chip" data-prompt="Summarize my recent training and consistency.">Summarize Training</button>\n    <button type="button" class="prompt-chip" data-prompt="Suggest my next workout based on my history and goal.">Suggest Routine</button>\n  </div>\n\n  <div id="senpai-chat-box" class="chat-box" role="log" aria-live="polite">\n    {% if chat_messages %}\n      {% for m in chat_messages %}\n        <div class="msg-wrap {{ \'user\' if m[\'role\'] == \'user\' else \'ai\' }}">\n          <span class="msg-meta">{{ \'You\' if m[\'role\'] == \'user\' else \'AI Senpai\' }}</span>\n          {% if m[\'role\'] == \'user\' %}\n            <div class="msg user">{{ m[\'content\'] }}</div>\n          {% else %}\n            <div class="msg ai" data-raw="{{ m[\'content\'] }}">{{ m[\'content\'] }}</div>\n          {% endif %}\n        </div>\n      {% endfor %}\n    {% else %}\n      <div class="msg-wrap ai">\n        <span class="msg-meta">AI Senpai</span>\n        <div class="msg ai">\n          <p>Ready, <strong>{{ current_user.username }}</strong>. Tell me what you trained in plain English—or use Voice or Camera Mode—and I will structure it into a workout preview for you to confirm.</p>\n          <p>You can also ask me to summarize your consistency, explain exercise form, or suggest your next session.</p>\n        </div>\n      </div>\n    {% endif %}\n  </div>\n\n  <form id="senpai-form">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    <div class="composer-shell">\n      <div class="senpai-input-bar">\n        <textarea id="senpai-prompt" rows="1" maxlength="1200" placeholder=\'Tell AI Senpai: "Bench press 4x8 at 70 kg, push-ups 3 sets of 20"\' required></textarea>\n        <button id="senpai-submit" class="button primary sm" type="submit" style="min-height:40px;padding:0 16px">\n          <span>Send</span>\n          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>\n        </button>\n      </div>\n      <div class="tool-btn-row">\n        <div class="row-between">\n          <button type="button" id="senpai-mic-btn" class="button sm secondary">\n            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>\n            <span>Voice</span>\n          </button>\n          <button type="button" id="senpai-cam-toggle" class="button sm secondary">\n            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>\n            <span>Camera</span>\n          </button>\n          <a class="button sm secondary" href="{{ url_for(\'new_workout\') }}">Manual Log</a>\n        </div>\n        <span style="font-size:11px;color:var(--muted)">Goal: <strong style="color:#e4e4ee">{{ prefs[\'fitness_goal\']|replace(\'_\', \' \')|title }}</strong> · <a href="{{ url_for(\'privacy\') }}#preferences" style="color:#ff6b81;text-decoration:none;font-weight:700">Edit</a></span>\n      </div>\n    </div>\n    <div id="senpai-status" class="status-hint" aria-live="polite"></div>\n  </form>\n\n  <div id="workout-preview-drawer" class="preview-drawer" hidden></div>\n\n  <div id="camera-assistant-drawer" class="camera-drawer" hidden>\n    <div class="row-between" style="margin-bottom:8px">\n      <div>\n        <div class="eyebrow">OPTIONAL ON-DEVICE POSE ASSISTANT</div>\n        <h3 style="margin:3px 0 0;font:800 20px var(--font-display)">CAMERA WORKOUT TRACKER</h3>\n      </div>\n      <span class="chip muted">LOCAL BROWSER ONLY</span>\n    </div>\n    <p style="margin:0 0 12px;font-size:12px;color:var(--text-2);line-height:1.55">\n      <strong>Privacy:</strong> Camera video is processed locally on your device using MediaPipe Pose Landmarker. Video is never recorded, stored, or uploaded to RepQuest servers. Camera stops immediately when you exit.\n    </p>\n    <div class="form-grid" style="margin-bottom:8px">\n      <div>\n        <label for="cam-exercise-select">Supported Movement</label>\n        <select id="cam-exercise-select" style="margin-bottom:0">\n          <option value="squat">Bodyweight Squats (hip-knee-ankle)</option>\n          <option value="pushup">Push-ups (shoulder-elbow-wrist)</option>\n          <option value="curl">Bicep Curls (shoulder-elbow-wrist)</option>\n        </select>\n      </div>\n      <div class="row-between" style="align-items:flex-end">\n        <button type="button" id="cam-start-btn" class="button sm primary">Enable Camera</button>\n        <button type="button" id="cam-stop-btn" class="button sm danger" disabled>Stop Camera</button>\n        <button type="button" id="cam-send-preview-btn" class="button sm secondary" disabled>Send to Preview</button>\n      </div>\n    </div>\n    <div class="camera-stage">\n      <video id="cam-video" playsinline muted></video>\n      <canvas id="cam-canvas"></canvas>\n    </div>\n    <div class="camera-hud">\n      <div class="camera-hud-box"><span>Counted Reps</span><strong id="cam-reps-val">0</strong></div>\n      <div class="camera-hud-box"><span>Pose Confidence</span><strong id="cam-conf-val">--</strong></div>\n      <div class="camera-hud-box"><span>Status</span><strong style="font-size:12px;font-family:var(--font-sans);font-weight:600;color:#d6d6e4" id="cam-cue-val">Camera off. Tap Enable Camera to start.</strong></div>\n    </div>\n  </div>\n\n  <div class="disclaimer">\n    <strong>Guidance Notice:</strong> AI Senpai and Camera Assistant provide general fitness guidance only—not medical advice or diagnosis. Always confirm extracted workouts before saving.\n  </div>\n</section>\n\n</div>\n{% endblock %}\n', 'workouts.html': '{% extends "base.html" %}\n{% block title %}Workouts — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> TRAINING LOG</div>\n    <h1>WORKOUT <span class="gradient-text">HISTORY.</span></h1>\n    <p>Log sessions through AI Senpai or manually below. Every set, volume total, and PR is stored permanently.</p>\n  </div>\n  <div class="row-between">\n    <a class="button sm secondary" href="{{ url_for(\'dashboard\') }}">Log via AI Senpai</a>\n    <a class="button sm primary" href="{{ url_for(\'new_workout\') }}">+ Manual Log</a>\n  </div>\n</section>\n\n<div class="filter-tabs">\n  <a class="filter-tab {{ \'active\' if not active_category else \'\' }}" href="{{ url_for(\'workouts\') }}">All</a>\n  <a class="filter-tab {{ \'active\' if active_category == \'gym\' else \'\' }}" href="{{ url_for(\'workouts\', category=\'gym\') }}">Gym</a>\n  <a class="filter-tab {{ \'active\' if active_category == \'bodyweight\' else \'\' }}" href="{{ url_for(\'workouts\', category=\'bodyweight\') }}">Bodyweight</a>\n  <a class="filter-tab {{ \'active\' if active_category == \'cardio\' else \'\' }}" href="{{ url_for(\'workouts\', category=\'cardio\') }}">Cardio</a>\n</div>\n\n{% if logged_exercises %}\n<div class="panel" style="padding:14px 16px;margin-bottom:16px">\n  <form method="get" action="{{ url_for(\'exercise_history\') }}" class="row-between">\n    <div style="flex:1;min-width:200px">\n      <label for="ex-lookup" style="margin-bottom:5px">Exercise-wise History Lookup</label>\n      <select id="ex-lookup" name="name" style="margin-bottom:0">\n        {% for ex_name in logged_exercises %}\n          <option value="{{ ex_name }}">{{ ex_name }}</option>\n        {% endfor %}\n      </select>\n    </div>\n    <button class="button sm secondary" type="submit" style="margin-top:20px">View History</button>\n  </form>\n</div>\n{% endif %}\n\n{% if workout_list %}\n  <div class="stack">\n    {% for w in workout_list %}\n      <article class="workout-card panel">\n        <div class="row-between">\n          <h3><a href="{{ url_for(\'workout_detail\', workout_id=w[\'id\']) }}">{{ w[\'title\'] }}</a></h3>\n          <div class="row-between">\n            <span class="chip">{{ w[\'category\'] }}</span>\n            <span class="chip green">+{{ w[\'xp_awarded\'] }} XP</span>\n          </div>\n        </div>\n        <div class="meta-row">\n          <span>Date: <strong>{{ w[\'workout_date\']|replace(\'T\', \' \') }}</strong></span>\n          <span>Duration: <strong>{{ w[\'duration_minutes\'] }} min</strong></span>\n          <span>Sets: <strong>{{ w[\'total_sets\'] }}</strong></span>\n          <span>Reps: <strong>{{ w[\'total_reps\'] }}</strong></span>\n          {% if w[\'total_volume\'] > 0 %}<span>Volume: <strong>{{ \'{:,.1f}\'.format(w[\'total_volume\']) }} kg</strong></span>{% endif %}\n          {% if w[\'total_distance_km\'] > 0 %}<span>Distance: <strong>{{ \'%.2f\'|format(w[\'total_distance_km\']) }} km</strong></span>{% endif %}\n        </div>\n        {% if w[\'notes\'] %}\n          <p style="margin:0;font-size:12px;color:var(--text-2)">{{ w[\'notes\'][:140] }}{{ \'...\' if w[\'notes\']|length > 140 else \'\' }}</p>\n        {% endif %}\n        <div class="row-between" style="margin-top:4px;padding-top:10px;border-top:1px solid var(--border)">\n          <div class="row-between">\n            <a class="button sm secondary" href="{{ url_for(\'workout_detail\', workout_id=w[\'id\']) }}">Details</a>\n            <a class="button sm secondary" href="{{ url_for(\'edit_workout\', workout_id=w[\'id\']) }}">Edit</a>\n          </div>\n          <form method="post" action="{{ url_for(\'delete_workout\', workout_id=w[\'id\']) }}" data-confirm="Delete this workout permanently? Associated workout XP and stats will be recalculated.">\n            <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n            <button class="button sm danger" type="submit">Delete</button>\n          </form>\n        </div>\n      </article>\n    {% endfor %}\n  </div>\n{% else %}\n  <div class="panel empty-state">\n    <div class="eyebrow">EMPTY LOG</div>\n    <h3>NO WORKOUTS FOUND</h3>\n    <p>Describe your workout to AI Senpai or use the manual form to start building your ledger.</p>\n    <a class="button primary" href="{{ url_for(\'dashboard\') }}">Open AI Senpai <span>↗</span></a>\n  </div>\n{% endif %}\n{% endblock %}\n', 'workout_form.html': '{% extends "base.html" %}\n{% block title %}{{ \'Edit Workout\' if is_edit else \'Manual Workout Log\' }} — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> {{ \'UPDATE SESSION\' if is_edit else \'MANUAL ENTRY\' }}</div>\n    <h1>{{ \'EDIT\' if is_edit else \'LOG\' }} <span class="gradient-text">WORKOUT.</span></h1>\n    <p>Add exercises and sets below. Volume, XP, PRs, achievements, and challenges are calculated server-side.</p>\n  </div>\n  <a class="button sm secondary" href="{{ url_for(\'workouts\') }}">← Back to Log</a>\n</section>\n\n<form class="panel form-panel" method="post" data-loading="true">\n  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n  <input type="hidden" name="submission_token" value="{{ submission_token }}">\n  <input type="hidden" id="exercises-json" name="exercises_json" value="[]">\n\n  <div class="form-grid">\n    <div>\n      <label for="title">Workout Title *</label>\n      <input id="title" name="title" type="text" maxlength="80" placeholder="e.g. Push Day A, Upper Body, 5K Run" value="{{ workout[\'title\'] if workout else \'\' }}" required>\n    </div>\n    <div>\n      <label for="workout-category">Primary Category *</label>\n      <select id="workout-category" name="category" required>\n        <option value="gym" {{ \'selected\' if workout and workout[\'category\'] == \'gym\' else \'\' }}>Gym Training</option>\n        <option value="bodyweight" {{ \'selected\' if workout and workout[\'category\'] == \'bodyweight\' else \'\' }}>Bodyweight Training</option>\n        <option value="cardio" {{ \'selected\' if workout and workout[\'category\'] == \'cardio\' else \'\' }}>Cardio</option>\n      </select>\n    </div>\n  </div>\n\n  <div class="form-grid">\n    <div>\n      <label for="workout_date">Workout Date &amp; Time *</label>\n      <input id="workout_date" name="workout_date" type="datetime-local" value="{{ workout[\'workout_date\'] if workout else default_date }}" required>\n    </div>\n    <div>\n      <label for="duration_minutes">Total Duration (minutes)</label>\n      <input id="duration_minutes" name="duration_minutes" type="number" min="0" max="1440" value="{{ workout[\'duration_minutes\'] if workout else 45 }}">\n    </div>\n  </div>\n\n  <div>\n    <label for="notes">Workout Notes (optional)</label>\n    <textarea id="notes" name="notes" maxlength="1000" placeholder="Energy level, sleep, progression notes...">{{ workout[\'notes\'] if workout else \'\' }}</textarea>\n  </div>\n\n  <div class="section-title" style="margin-top:12px">\n    <div><span class="eyebrow">EXERCISES &amp; SETS</span><h2>SESSION BREAKDOWN</h2></div>\n    <button type="button" id="add-exercise-btn" class="button sm secondary">+ Add Exercise</button>\n  </div>\n\n  <div id="workout-builder" data-initial=\'{{ initial_exercises_json }}\'>\n    <div id="exercises-container"></div>\n  </div>\n\n  <div class="volume-banner">\n    <span>Estimated Sets: <strong id="live-sets-value">0</strong></span>\n    <span>Estimated Lifted Volume: <strong id="live-volume-value">0 kg</strong></span>\n  </div>\n\n  <button class="button primary full" type="submit">{{ \'Save Workout Changes\' if is_edit else \'Complete Workout & Claim XP\' }} <span>↗</span></button>\n</form>\n{% endblock %}\n', 'workout_detail.html': '{% extends "base.html" %}\n{% block title %}{{ workout[\'title\'] }} — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> {{ workout[\'category\']|upper }} SESSION</div>\n    <h1>{{ workout[\'title\'] }}</h1>\n    <p>{{ workout[\'workout_date\']|replace(\'T\', \' \') }} · {{ workout[\'duration_minutes\'] }} min · <strong style="color:#6ee7b7">+{{ workout[\'xp_awarded\'] }} XP</strong></p>\n  </div>\n  <div class="row-between">\n    <a class="button sm secondary" href="{{ url_for(\'edit_workout\', workout_id=workout[\'id\']) }}">Edit</a>\n    <form method="post" action="{{ url_for(\'delete_workout\', workout_id=workout[\'id\']) }}" data-confirm="Delete this workout permanently?">\n      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n      <button class="button sm danger" type="submit">Delete</button>\n    </form>\n  </div>\n</section>\n\n<div class="kpi-grid">\n  <div class="panel kpi-card"><span>Total Sets</span><strong>{{ workout[\'total_sets\'] }}</strong></div>\n  <div class="panel kpi-card"><span>Total Reps</span><strong>{{ workout[\'total_reps\'] }}</strong></div>\n  <div class="panel kpi-card"><span>Total Volume</span><strong>{{ \'{:,.1f}\'.format(workout[\'total_volume\']) }} kg</strong></div>\n  <div class="panel kpi-card"><span>Cardio Distance</span><strong>{{ \'%.2f\'|format(workout[\'total_distance_km\']) }} km</strong></div>\n  <div class="panel kpi-card"><span>Duration</span><strong>{{ workout[\'duration_minutes\'] }} min</strong></div>\n  <div class="panel kpi-card"><span>XP Earned</span><strong style="color:#6ee7b7">+{{ workout[\'xp_awarded\'] }}</strong></div>\n</div>\n\n{% if workout[\'notes\'] %}\n<div class="panel" style="padding:16px 18px;margin-bottom:16px">\n  <div class="eyebrow" style="margin-bottom:6px">SESSION NOTES</div>\n  <p style="margin:0;font-size:13px;color:var(--text-2);line-height:1.6">{{ workout[\'notes\'] }}</p>\n</div>\n{% endif %}\n\n<div class="stack">\n  {% for ex in exercises %}\n    <article class="panel" style="padding:17px 19px">\n      <div class="row-between" style="margin-bottom:10px">\n        <div>\n          <h3 style="margin:0;font:800 21px var(--font-display)">{{ ex[\'name\'] }}</h3>\n          <span class="eyebrow">{{ ex[\'category\'] }} · Rest {{ ex[\'rest_seconds\'] }}s</span>\n        </div>\n        <a class="button sm secondary" href="{{ url_for(\'exercise_history\', name=ex[\'name\']) }}">Exercise History</a>\n      </div>\n      {% if ex[\'notes\'] %}<p style="margin:0 0 10px;font-size:12px;color:var(--text-2)">{{ ex[\'notes\'] }}</p>{% endif %}\n      <div class="table-wrap">\n        <table>\n          <thead><tr><th>Set</th><th>Reps</th><th>Weight (kg)</th><th>Distance (km)</th><th>Duration (s)</th><th>Volume (kg)</th></tr></thead>\n          <tbody>\n            {% for s in ex[\'sets\'] %}\n            <tr>\n              <td><span class="chip muted">#{{ s[\'set_number\'] }}</span></td>\n              <td>{{ s[\'reps\'] }}</td>\n              <td>{{ s[\'weight_kg\'] }}</td>\n              <td>{{ s[\'distance_km\'] }}</td>\n              <td>{{ s[\'duration_seconds\'] }}</td>\n              <td><strong>{{ \'{:,.1f}\'.format(s[\'volume\']) }}</strong></td>\n            </tr>\n            {% endfor %}\n          </tbody>\n        </table>\n      </div>\n    </article>\n  {% endfor %}\n</div>\n{% endblock %}\n', 'exercise_history.html': '{% extends "base.html" %}\n{% block title %}{{ exercise_name }} History — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> EXERCISE TELEMETRY</div>\n    <h1>{{ exercise_name|upper }}</h1>\n    <p>All logged sessions and Personal Records for this movement.</p>\n  </div>\n  <a class="button sm secondary" href="{{ url_for(\'workouts\') }}">← Back to Workouts</a>\n</section>\n\n{% if prs %}\n<div class="kpi-grid">\n  {% for pr in prs %}\n  <div class="panel kpi-card" style="border-color:rgba(251,191,36,0.34)">\n    <span>PR · {{ pr[\'record_type\']|replace(\'_\', \' \') }}</span>\n    <strong style="color:#fde68a">{{ \'{:,.1f}\'.format(pr[\'record_value\']) }} {{ pr[\'unit\'] }}</strong>\n    <small>{{ pr[\'achieved_at\'][:10] }}</small>\n  </div>\n  {% endfor %}\n</div>\n{% endif %}\n\n{% if sessions %}\n<div class="stack">\n  {% for sess in sessions %}\n  <article class="panel" style="padding:17px 19px">\n    <div class="row-between" style="margin-bottom:8px">\n      <h3 style="margin:0;font:800 19px var(--font-display)">\n        <a href="{{ url_for(\'workout_detail\', workout_id=sess[\'workout_id\']) }}" style="color:#fff;text-decoration:none">{{ sess[\'workout_title\'] }}</a>\n      </h3>\n      <span class="chip">{{ sess[\'workout_date\'][:10] }}</span>\n    </div>\n    <div class="meta-row">\n      <span>Sets: <strong>{{ sess[\'sets\']|length }}</strong></span>\n      <span>Total Reps: <strong>{{ sess[\'total_reps\'] }}</strong></span>\n      <span>Max Weight: <strong>{{ sess[\'max_weight\'] }} kg</strong></span>\n      <span>Volume: <strong>{{ \'{:,.1f}\'.format(sess[\'total_volume\']) }} kg</strong></span>\n      {% if sess[\'total_distance\'] > 0 %}<span>Distance: <strong>{{ \'%.2f\'|format(sess[\'total_distance\']) }} km</strong></span>{% endif %}\n    </div>\n  </article>\n  {% endfor %}\n</div>\n{% else %}\n<div class="panel empty-state">\n  <h3>NO SESSIONS FOUND</h3>\n  <p>You haven\'t logged any sessions for "{{ exercise_name }}" yet.</p>\n</div>\n{% endif %}\n{% endblock %}\n', 'achievements.html': '{% extends "base.html" %}\n{% block title %}Achievements — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> MILESTONES &amp; BADGES</div>\n    <h1>ACHIEVEMENT <span class="gradient-text">VAULT.</span></h1>\n    <p>{{ unlocked_count }} of {{ achievements_list|length }} unlocked automatically from your verified server-side stats.</p>\n  </div>\n  <span class="rank-tag">{{ unlocked_count }}/{{ achievements_list|length }} UNLOCKED</span>\n</section>\n\n<div class="ach-grid">\n  {% for a in achievements_list %}\n    <article class="panel ach-card {{ \'unlocked\' if a.unlocked else \'locked\' }}">\n      <div class="ach-icon">{{ a.icon }}</div>\n      <div class="ach-body">\n        <div class="row-between">\n          <h3>{{ a.title }}</h3>\n          {% if a.unlocked %}\n            <span class="chip green">UNLOCKED · +{{ a.xp_reward }} XP</span>\n          {% else %}\n            <span class="chip muted">+{{ a.xp_reward }} XP</span>\n          {% endif %}\n        </div>\n        <p>{{ a.description }}</p>\n        <div class="xp-track {{ \'green\' if a.unlocked else \'\' }}"><i style="width:{{ a.percent }}%"></i></div>\n        <div class="row-between" style="margin-top:7px;font-size:10.5px;color:var(--muted)">\n          <span>{{ a.current_display }} / {{ a.target_display }}</span>\n          <span>{% if a.unlocked %}Earned {{ a.unlocked_at[:10] }}{% else %}{{ a.percent }}%{% endif %}</span>\n        </div>\n      </div>\n    </article>\n  {% endfor %}\n</div>\n{% endblock %}\n', 'challenges.html': '{% extends "base.html" %}\n{% block title %}Challenges — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> ACTIVE QUESTS</div>\n    <h1>DAILY &amp; WEEKLY <span class="gradient-text">CHALLENGES.</span></h1>\n    <p>Quest progress updates automatically whenever you log or edit a workout.</p>\n  </div>\n  <span class="rank-tag">{{ completed_history|length }} COMPLETED</span>\n</section>\n\n<div class="section-title"><div><span class="eyebrow">RESETS DAILY ({{ today_key }})</span><h2>DAILY CHALLENGES</h2></div></div>\n<div class="stack">\n  {% for c in daily_challenges %}\n    <article class="panel" style="padding:17px 19px">\n      <div class="row-between">\n        <div>\n          <h3 style="margin:0;font:800 19px var(--font-display)">{{ c.title }}</h3>\n          <p style="margin:3px 0 0;font-size:12px;color:var(--text-2)">{{ c.description }}</p>\n        </div>\n        {% if c.completed %}\n          <span class="chip green">COMPLETED · +{{ c.xp_reward }} XP</span>\n        {% else %}\n          <span class="chip">+{{ c.xp_reward }} XP</span>\n        {% endif %}\n      </div>\n      <div class="xp-track {{ \'green\' if c.completed else \'\' }}"><i style="width:{{ c.percent }}%"></i></div>\n      <div class="row-between" style="margin-top:7px;font-size:11px;color:var(--muted)">\n        <span>Progress: <strong style="color:#e6e6f0">{{ c.current_display }} / {{ c.target_display }}</strong></span>\n        <span>{{ c.percent }}%</span>\n      </div>\n    </article>\n  {% endfor %}\n</div>\n\n<div class="section-title"><div><span class="eyebrow">RESETS WEEKLY ({{ week_key }})</span><h2>WEEKLY CHALLENGES</h2></div></div>\n<div class="stack">\n  {% for c in weekly_challenges %}\n    <article class="panel" style="padding:17px 19px">\n      <div class="row-between">\n        <div>\n          <h3 style="margin:0;font:800 19px var(--font-display)">{{ c.title }}</h3>\n          <p style="margin:3px 0 0;font-size:12px;color:var(--text-2)">{{ c.description }}</p>\n        </div>\n        {% if c.completed %}\n          <span class="chip green">COMPLETED · +{{ c.xp_reward }} XP</span>\n        {% else %}\n          <span class="chip">+{{ c.xp_reward }} XP</span>\n        {% endif %}\n      </div>\n      <div class="xp-track {{ \'green\' if c.completed else \'\' }}"><i style="width:{{ c.percent }}%"></i></div>\n      <div class="row-between" style="margin-top:7px;font-size:11px;color:var(--muted)">\n        <span>Progress: <strong style="color:#e6e6f0">{{ c.current_display }} / {{ c.target_display }}</strong></span>\n        <span>{{ c.percent }}%</span>\n      </div>\n    </article>\n  {% endfor %}\n</div>\n\n<div class="section-title"><div><span class="eyebrow">PERSONAL TARGETS</span><h2>CUSTOM CHALLENGES</h2></div></div>\n{% if custom_challenges %}\n<div class="stack" style="margin-bottom:16px">\n  {% for c in custom_challenges %}\n    <article class="panel" style="padding:17px 19px">\n      <div class="row-between">\n        <div>\n          <h3 style="margin:0;font:800 19px var(--font-display)">{{ c.title }}</h3>\n          <p style="margin:3px 0 0;font-size:12px;color:var(--text-2)">{{ c.description }}</p>\n        </div>\n        <div class="row-between">\n          {% if c.completed %}\n            <span class="chip green">COMPLETED · +{{ c.xp_reward }} XP</span>\n          {% else %}\n            <span class="chip gold">+{{ c.xp_reward }} XP</span>\n          {% endif %}\n          <form method="post" action="{{ url_for(\'delete_custom_challenge\', challenge_id=c.id) }}" data-confirm="Delete this custom challenge?">\n            <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n            <button class="button sm danger" type="submit">Delete</button>\n          </form>\n        </div>\n      </div>\n      <div class="xp-track {{ \'green\' if c.completed else \'\' }}"><i style="width:{{ c.percent }}%"></i></div>\n      <div class="row-between" style="margin-top:7px;font-size:11px;color:var(--muted)">\n        <span>Since {{ c.created_at[:10] }}: <strong style="color:#e6e6f0">{{ c.current_display }} / {{ c.target_display }}</strong></span>\n        <span>{{ c.percent }}%</span>\n      </div>\n    </article>\n  {% endfor %}\n</div>\n{% endif %}\n\n<form class="panel form-panel" method="post" action="{{ url_for(\'create_custom_challenge\') }}" data-loading="true">\n  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n  <div class="eyebrow" style="margin-bottom:12px">CREATE PERSONAL QUEST</div>\n  <div class="form-grid">\n    <div>\n      <label for="ch-title">Challenge Title *</label>\n      <input id="ch-title" name="title" type="text" maxlength="80" placeholder="e.g. 20K Volume Month" required>\n    </div>\n    <div>\n      <label for="ch-metric">Tracked Metric *</label>\n      <select id="ch-metric" name="metric" required>\n        <option value="workouts">Workouts Completed</option>\n        <option value="volume_kg">Total Volume (kg)</option>\n        <option value="reps">Total Repetitions</option>\n        <option value="cardio_km">Cardio Distance (km)</option>\n        <option value="duration_min">Training Time (minutes)</option>\n      </select>\n    </div>\n  </div>\n  <div class="form-grid">\n    <div>\n      <label for="ch-target">Target Value *</label>\n      <input id="ch-target" name="target_value" type="number" min="1" max="1000000" step="any" placeholder="e.g. 12" required>\n    </div>\n    <div>\n      <label for="ch-desc">Description (optional)</label>\n      <input id="ch-desc" name="description" type="text" maxlength="200" placeholder="What are you aiming for?">\n    </div>\n  </div>\n  <button class="button primary" type="submit">Create Custom Challenge <span>↗</span></button>\n</form>\n\n{% if completed_history %}\n<div class="section-title"><div><span class="eyebrow">PAST VICTORIES</span><h2>CHALLENGE HISTORY</h2></div></div>\n<div class="panel table-wrap">\n  <table>\n    <thead><tr><th>Challenge</th><th>Type</th><th>Period</th><th>XP</th><th>Completed</th></tr></thead>\n    <tbody>\n      {% for h in completed_history %}\n      <tr>\n        <td><strong>{{ h[\'title\'] }}</strong></td>\n        <td><span class="chip">{{ h[\'challenge_type\'] }}</span></td>\n        <td>{{ h[\'period_key\'] }}</td>\n        <td><strong style="color:#6ee7b7">+{{ h[\'xp_awarded\'] }}</strong></td>\n        <td style="color:var(--muted)">{{ (h[\'completed_at\'] or \'\')[:16] }}</td>\n      </tr>\n      {% endfor %}\n    </tbody>\n  </table>\n</div>\n{% endif %}\n{% endblock %}\n', 'stats.html': '{% extends "base.html" %}\n{% block title %}Statistics — RepQuest{% endblock %}\n{% block content %}\n<section class="page-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> REAL-TIME TELEMETRY</div>\n    <h1>TRAINING <span class="gradient-text">STATISTICS.</span></h1>\n    <p>Every metric below is computed directly from your persisted server-side workout database.</p>\n  </div>\n  <a class="button sm primary" href="{{ url_for(\'dashboard\') }}">Log with AI Senpai</a>\n</section>\n\n<div class="kpi-grid">\n  <div class="panel kpi-card"><span>Total Workouts</span><strong>{{ stats.total_workouts }}</strong><small>{{ stats.avg_per_week }} / week avg</small></div>\n  <div class="panel kpi-card"><span>Training Time</span><strong>{{ stats.total_duration_min }} min</strong><small>{{ \'%.1f\'|format(stats.total_duration_min / 60) }} hours</small></div>\n  <div class="panel kpi-card"><span>Sets / Reps</span><strong>{{ stats.total_sets }} / {{ \'{:,}\'.format(stats.total_reps) }}</strong><small>All categories</small></div>\n  <div class="panel kpi-card"><span>Total Volume</span><strong>{{ \'{:,.0f}\'.format(stats.total_volume) }} kg</strong><small>Gym &amp; weighted sets</small></div>\n  <div class="panel kpi-card"><span>Cardio Distance</span><strong>{{ \'%.2f\'|format(stats.total_cardio_km) }} km</strong><small>Total logged distance</small></div>\n  <div class="panel kpi-card"><span>Streaks</span><strong>{{ stats.current_streak }}d</strong><small>Best streak: {{ stats.best_streak }}d</small></div>\n</div>\n\n<div class="panel chart-panel">\n  <h3>CATEGORY DISTRIBUTION</h3>\n  {% if stats.total_workouts > 0 %}\n    <div class="dist-bar">\n      <div class="dist-gym" style="width:{{ stats.cat_pct.gym }}%"></div>\n      <div class="dist-bw" style="width:{{ stats.cat_pct.bodyweight }}%"></div>\n      <div class="dist-cardio" style="width:{{ stats.cat_pct.cardio }}%"></div>\n    </div>\n    <div class="meta-row">\n      <span><strong style="color:#ff4b64">● Gym:</strong> {{ stats.cat_counts.gym }} ({{ stats.cat_pct.gym }}%)</span>\n      <span><strong style="color:#fbbf24">● Bodyweight:</strong> {{ stats.cat_counts.bodyweight }} ({{ stats.cat_pct.bodyweight }}%)</span>\n      <span><strong style="color:#34d399">● Cardio:</strong> {{ stats.cat_counts.cardio }} ({{ stats.cat_pct.cardio }}%)</span>\n    </div>\n  {% else %}\n    <p style="color:var(--muted);font-size:12.5px;margin:0">Log workouts to see your training split.</p>\n  {% endif %}\n</div>\n\n<div class="form-grid">\n  <div class="panel chart-panel">\n    <h3>WEEKLY ACTIVITY (LAST 8 WEEKS)</h3>\n    <div class="bar-chart">\n      {% for wk in stats.weekly_series %}\n      <div class="bar-col">\n        <div class="bar-val">{{ wk.count }}</div>\n        <div class="bar-fill" style="height:{{ wk.height_pct }}%"></div>\n        <div class="bar-lbl">{{ wk.label }}</div>\n      </div>\n      {% endfor %}\n    </div>\n  </div>\n  <div class="panel chart-panel">\n    <h3>MONTHLY ACTIVITY (LAST 6 MONTHS)</h3>\n    <div class="bar-chart">\n      {% for mo in stats.monthly_series %}\n      <div class="bar-col">\n        <div class="bar-val">{{ mo.count }}</div>\n        <div class="bar-fill" style="height:{{ mo.height_pct }}%"></div>\n        <div class="bar-lbl">{{ mo.label }}</div>\n      </div>\n      {% endfor %}\n    </div>\n  </div>\n</div>\n\n<div class="panel chart-panel">\n  <div class="row-between" style="margin-bottom:10px">\n    <h3 style="margin:0">EXERCISE-WISE PROGRESS</h3>\n    {% if exercise_names %}\n      <select id="exercise-progress-select" style="width:auto;min-width:190px;margin-bottom:0">\n        {% for name in exercise_names %}\n          <option value="{{ name }}">{{ name }}</option>\n        {% endfor %}\n      </select>\n    {% endif %}\n  </div>\n  <div id="exercise-progress-chart">\n    {% if not exercise_names %}\n      <p style="color:var(--muted);font-size:12.5px;margin:0">Log exercises in your workouts to unlock progression charts.</p>\n    {% endif %}\n  </div>\n  <script id="exercise-progress-data" type="application/json">{{ exercise_progress_json|safe }}</script>\n</div>\n\n<div class="section-title"><div><span class="eyebrow">ALL-TIME BESTS</span><h2>PERSONAL RECORDS</h2></div></div>\n{% if personal_records %}\n<div class="panel table-wrap">\n  <table>\n    <thead><tr><th>Exercise</th><th>Category</th><th>Record</th><th>Value</th><th>Date</th></tr></thead>\n    <tbody>\n      {% for pr in personal_records %}\n      <tr>\n        <td><a href="{{ url_for(\'exercise_history\', name=pr[\'exercise_name\']) }}" style="color:#fff;font-weight:700;text-decoration:none">{{ pr[\'exercise_name\'] }}</a></td>\n        <td><span class="chip">{{ pr[\'category\'] }}</span></td>\n        <td>{{ pr[\'record_type\']|replace(\'_\', \' \')|title }}</td>\n        <td><strong style="color:#fde68a">{{ \'{:,.1f}\'.format(pr[\'record_value\']) }} {{ pr[\'unit\'] }}</strong></td>\n        <td style="color:var(--muted)">{{ pr[\'achieved_at\'][:10] }}</td>\n      </tr>\n      {% endfor %}\n    </tbody>\n  </table>\n</div>\n{% else %}\n<div class="panel empty-state">\n  <h3>NO PERSONAL RECORDS YET</h3>\n  <p>Log your first weighted, bodyweight, or cardio exercise to establish your baseline PRs.</p>\n</div>\n{% endif %}\n{% endblock %}\n', 'privacy.html': '{% extends "base.html" %}\n{% block title %}Preferences &amp; Privacy — RepQuest{% endblock %}\n{% block content %}\n<section class="privacy-wrap">\n  <div class="page-head" style="margin-bottom:14px">\n    <div>\n      <div class="eyebrow"><span class="pulse"></span> ACCOUNT, GOALS &amp; DATA</div>\n      <h1>PREFERENCES &amp; <span class="gradient-text">PRIVACY.</span></h1>\n      <p>Personalize AI Senpai\'s coaching context and manage your permanently stored RepQuest account.</p>\n    </div>\n  </div>\n\n  {% if current_user.is_authenticated %}\n  <form id="preferences" class="panel form-panel" method="post" action="{{ url_for(\'save_preferences\') }}" style="margin-top:12px">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    <div class="eyebrow" style="margin-bottom:12px">AI SENPAI PERSONALIZATION GOALS</div>\n    <div class="form-grid">\n      <div>\n        <label for="fitness_goal">Primary Goal</label>\n        <select id="fitness_goal" name="fitness_goal">\n          <option value="strength" {{ \'selected\' if prefs[\'fitness_goal\'] == \'strength\' else \'\' }}>Strength / Powerlifting</option>\n          <option value="hypertrophy" {{ \'selected\' if prefs[\'fitness_goal\'] == \'hypertrophy\' else \'\' }}>Muscle Growth (Hypertrophy)</option>\n          <option value="fat_loss" {{ \'selected\' if prefs[\'fitness_goal\'] == \'fat_loss\' else \'\' }}>Fat Loss &amp; Conditioning</option>\n          <option value="endurance" {{ \'selected\' if prefs[\'fitness_goal\'] == \'endurance\' else \'\' }}>Cardio &amp; Endurance</option>\n          <option value="general_fitness" {{ \'selected\' if prefs[\'fitness_goal\'] == \'general_fitness\' else \'\' }}>General Fitness</option>\n        </select>\n      </div>\n      <div>\n        <label for="experience_level">Experience Level</label>\n        <select id="experience_level" name="experience_level">\n          <option value="beginner" {{ \'selected\' if prefs[\'experience_level\'] == \'beginner\' else \'\' }}>Beginner</option>\n          <option value="intermediate" {{ \'selected\' if prefs[\'experience_level\'] == \'intermediate\' else \'\' }}>Intermediate</option>\n          <option value="advanced" {{ \'selected\' if prefs[\'experience_level\'] == \'advanced\' else \'\' }}>Advanced</option>\n        </select>\n      </div>\n    </div>\n    <div class="form-grid">\n      <div>\n        <label for="weekly_target_days">Target Training Days / Week</label>\n        <input id="weekly_target_days" name="weekly_target_days" type="number" min="1" max="7" value="{{ prefs[\'weekly_target_days\'] }}">\n      </div>\n      <div>\n        <label for="pref_notes">Training Notes / Equipment (optional)</label>\n        <input id="pref_notes" name="notes" type="text" maxlength="200" placeholder="e.g. Commercial gym, 6-day split" value="{{ prefs[\'notes\'] }}">\n      </div>\n    </div>\n    <button class="button primary" type="submit">Save Preferences</button>\n  </form>\n  {% endif %}\n\n  <article class="panel privacy-panel">\n    <h2>Permanent server-side storage</h2>\n    <p>RepQuest stores your account, workouts, sets, PRs, XP transactions, achievements, challenges, preferences, and AI Senpai chat history in a persistent server-side database (PostgreSQL on Render or persistent-disk SQLite). Data is never stored only in browser memory.</p>\n    <h2>Account isolation</h2>\n    <p>Every record is strictly scoped to your account ID. Your profile is private and not publicly browseable.</p>\n    <h2>Voice &amp; Camera privacy</h2>\n    <p>Voice input uses your browser\'s speech recognition API only when you tap the microphone button. Camera Mode uses on-device pose estimation locally in your browser—video is never recorded, stored, or uploaded to RepQuest servers.</p>\n    <h2>Account deletion</h2>\n    <p>Deleting your account permanently removes your user record and cascades to all workouts, sets, PRs, XP transactions, achievements, challenges, preferences, and AI messages.</p>\n  </article>\n\n  {% if current_user.is_authenticated %}\n  <form class="panel delete-panel" method="post" data-confirm="Delete your RepQuest account and all workout history? This cannot be undone.">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    <h2>Danger Zone · Delete Account</h2>\n    <label for="delete-password">Confirm your password</label>\n    <input id="delete-password" name="password" type="password" autocomplete="current-password" required>\n    <button class="button danger full" type="submit">Permanently delete account</button>\n  </form>\n  {% else %}\n  <p class="form-switch"><a href="{{ url_for(\'login\') }}">Sign in</a> to manage preferences or delete your account.</p>\n  {% endif %}\n</section>\n{% endblock %}\n', 'error.html': '{% extends "base.html" %}\n{% block title %}{{ code }} — RepQuest{% endblock %}\n{% block content %}\n<section class="error-state panel-glass">\n  <div class="eyebrow"><span class="pulse"></span> SYSTEM MESSAGE · {{ code }}</div>\n  <h1>{{ code }}</h1>\n  <p>{{ message }}</p>\n  <a class="button primary" href="{{ url_for(\'dashboard\') if current_user.is_authenticated else url_for(\'index\') }}">Return home</a>\n</section>\n{% endblock %}\n'}
STATIC_ASSETS = {'css/style.css': '\n:root {\n  color-scheme: dark;\n  --bg-0: #050508;\n  --bg-1: #0a0a10;\n  --surface: #111118;\n  --surface-2: #171722;\n  --glass: rgba(18, 18, 26, 0.72);\n  --glass-strong: rgba(14, 14, 21, 0.88);\n  --border: rgba(255, 255, 255, 0.08);\n  --border-strong: rgba(255, 255, 255, 0.14);\n  --border-red: rgba(255, 46, 76, 0.36);\n  --text: #f5f5f8;\n  --text-2: #b4b4c4;\n  --muted: #7c7c8e;\n  --crimson: #ff2e4c;\n  --crimson-deep: #b80c2c;\n  --crimson-soft: rgba(255, 46, 76, 0.14);\n  --crimson-glow: rgba(255, 46, 76, 0.28);\n  --emerald: #34d399;\n  --emerald-soft: rgba(52, 211, 153, 0.14);\n  --gold: #fbbf24;\n  --gold-soft: rgba(251, 191, 36, 0.14);\n  --radius-sm: 8px;\n  --radius: 14px;\n  --radius-lg: 18px;\n  --shadow-card: 0 18px 46px rgba(0, 0, 0, 0.48), inset 0 1px 0 rgba(255, 255, 255, 0.05);\n  --shadow-red: 0 10px 30px rgba(255, 46, 76, 0.24);\n  --font-sans: \'Inter\', system-ui, -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif;\n  --font-display: \'Barlow Condensed\', Impact, \'Arial Narrow\', sans-serif;\n}\n\n*, *::before, *::after { box-sizing: border-box; }\n\nhtml {\n  min-height: 100%;\n  background: var(--bg-0);\n  -webkit-tap-highlight-color: transparent;\n  scroll-behavior: smooth;\n}\n\nbody {\n  margin: 0;\n  min-height: 100dvh;\n  background:\n    radial-gradient(900px 420px at 50% -140px, rgba(255, 46, 76, 0.18), transparent 65%),\n    radial-gradient(520px 380px at 100% 25%, rgba(184, 12, 44, 0.10), transparent 70%),\n    var(--bg-0);\n  color: var(--text);\n  font-family: var(--font-sans);\n  font-size: 14px;\n  line-height: 1.55;\n  overflow-x: hidden;\n  -webkit-font-smoothing: antialiased;\n}\n\n/* Subtle futuristic background grid & ambient light */\n.bg-grid {\n  position: fixed;\n  inset: 0;\n  pointer-events: none;\n  z-index: 0;\n  background-image:\n    linear-gradient(rgba(255, 255, 255, 0.022) 1px, transparent 1px),\n    linear-gradient(90deg, rgba(255, 255, 255, 0.022) 1px, transparent 1px);\n  background-size: 48px 48px;\n  mask-image: radial-gradient(ellipse at 50% 0%, #000 20%, transparent 78%);\n  -webkit-mask-image: radial-gradient(ellipse at 50% 0%, #000 20%, transparent 78%);\n}\n\n.ambient {\n  position: fixed;\n  pointer-events: none;\n  filter: blur(110px);\n  opacity: 0.14;\n  z-index: 0;\n  border-radius: 50%;\n}\n.ambient-one { width: 280px; height: 280px; background: #ff2445; top: 14%; left: -140px; }\n.ambient-two { width: 240px; height: 240px; background: #9c0826; right: -120px; top: 55%; }\n\n.topbar, .page, .footer, .mobile-nav { position: relative; z-index: 1; }\n\n/* Header / Topbar */\n.topbar {\n  height: 64px;\n  padding: 0 max(16px, calc((100% - 1080px) / 2));\n  display: flex;\n  align-items: center;\n  justify-content: space-between;\n  gap: 12px;\n  border-bottom: 1px solid var(--border);\n  background: rgba(7, 7, 11, 0.82);\n  backdrop-filter: blur(20px);\n  -webkit-backdrop-filter: blur(20px);\n  position: sticky;\n  top: 0;\n  z-index: 40;\n}\n\n.brand {\n  display: inline-flex;\n  align-items: center;\n  gap: 10px;\n  color: #fff;\n  text-decoration: none;\n  font-weight: 900;\n  letter-spacing: 1.8px;\n  font-size: 15px;\n  flex-shrink: 0;\n}\n\n.brand-mark {\n  display: grid;\n  place-items: center;\n  width: 32px;\n  height: 32px;\n  background: linear-gradient(145deg, var(--crimson), #800820);\n  clip-path: polygon(0 0, 100% 0, 100% 76%, 50% 100%, 0 76%);\n  font-family: var(--font-display);\n  font-size: 21px;\n  font-weight: 900;\n  box-shadow: 0 0 20px rgba(255, 46, 76, 0.35);\n}\n\n.accent { color: var(--crimson); }\n\n.desktop-nav {\n  display: flex;\n  align-items: center;\n  gap: 4px;\n  padding: 4px;\n  border-radius: 11px;\n  background: rgba(255, 255, 255, 0.03);\n  border: 1px solid var(--border);\n}\n\n.nav-link {\n  color: var(--text-2);\n  text-decoration: none;\n  font-size: 12px;\n  font-weight: 700;\n  letter-spacing: 0.2px;\n  padding: 7px 12px;\n  border-radius: 8px;\n  transition: color 0.16s ease, background 0.16s ease;\n}\n\n.nav-link:hover { color: #fff; background: rgba(255, 255, 255, 0.06); }\n.nav-link.active {\n  color: #fff;\n  background: linear-gradient(135deg, rgba(255, 46, 76, 0.24), rgba(184, 12, 44, 0.16));\n  box-shadow: inset 0 0 0 1px rgba(255, 46, 76, 0.38);\n}\n\n.top-user {\n  display: flex;\n  align-items: center;\n  gap: 10px;\n  font-size: 12px;\n  color: var(--text-2);\n  flex-shrink: 0;\n}\n\n.user-pill {\n  display: inline-flex;\n  align-items: center;\n  gap: 7px;\n  padding: 5px 10px;\n  border-radius: 999px;\n  background: rgba(255, 255, 255, 0.04);\n  border: 1px solid var(--border);\n  color: #fff;\n  font-weight: 600;\n  font-size: 12px;\n}\n\n.online-dot, .pulse {\n  display: inline-block;\n  width: 7px;\n  height: 7px;\n  border-radius: 50%;\n  background: var(--crimson);\n  box-shadow: 0 0 10px var(--crimson);\n}\n\n.pulse { animation: rq-pulse 2.2s infinite ease-in-out; }\n@keyframes rq-pulse {\n  0%, 100% { opacity: 1; transform: scale(1); }\n  50% { opacity: 0.45; transform: scale(0.85); }\n}\n\n.logout-form { margin: 0; }\n.text-button {\n  border: 0;\n  background: none;\n  color: var(--text-2);\n  text-decoration: none;\n  font: 600 12px var(--font-sans);\n  cursor: pointer;\n  padding: 6px 9px;\n  border-radius: 7px;\n  transition: color 0.15s, background 0.15s;\n}\n.text-button:hover { color: #fff; background: rgba(255, 255, 255, 0.06); }\n\n/* Main Page Container */\n.page {\n  width: min(100% - 28px, 1020px);\n  margin: 0 auto;\n  min-height: calc(100dvh - 130px);\n  padding: 26px 0 96px;\n}\n\n/* Footer */\n.footer {\n  text-align: center;\n  color: #606072;\n  font-size: 10px;\n  letter-spacing: 1.8px;\n  padding: 20px 14px 96px;\n  border-top: 1px solid var(--border);\n  display: flex;\n  flex-direction: column;\n  align-items: center;\n  gap: 8px;\n}\n.footer span { color: var(--crimson); padding: 0 5px; }\n.footer-credit { font-size: 11px; color: var(--muted); letter-spacing: 0.3px; }\n.footer-credit a, .privacy-link { color: #ff6b81; text-decoration: none; }\n.footer-credit a { display: inline-flex; align-items: center; gap: 5px; font-weight: 700; }\n.footer-credit a:hover, .privacy-link:hover { text-decoration: underline; }\n.instagram-icon { width: 14px; height: 14px; }\n.privacy-link { font-size: 11px; letter-spacing: 0.4px; }\n\n/* Mobile Floating Bottom Dock */\n.mobile-nav {\n  display: none;\n  position: fixed;\n  bottom: 0;\n  left: 0;\n  right: 0;\n  z-index: 50;\n  background: rgba(10, 10, 16, 0.92);\n  backdrop-filter: blur(22px);\n  -webkit-backdrop-filter: blur(22px);\n  border-top: 1px solid rgba(255, 255, 255, 0.1);\n  padding: 7px 8px calc(7px + env(safe-area-inset-bottom));\n  grid-template-columns: repeat(5, 1fr);\n  gap: 4px;\n}\n\n.mobile-nav a {\n  display: flex;\n  flex-direction: column;\n  align-items: center;\n  justify-content: center;\n  gap: 4px;\n  text-decoration: none;\n  color: var(--muted);\n  font-size: 10px;\n  font-weight: 700;\n  padding: 6px 2px;\n  border-radius: 10px;\n  transition: color 0.15s, background 0.15s;\n}\n\n.mobile-nav a svg { width: 19px; height: 19px; stroke-width: 2; }\n.mobile-nav a.active {\n  color: #ff4d67;\n  background: rgba(255, 46, 76, 0.14);\n}\n\n/* Typography & Section Heads */\n.eyebrow {\n  display: inline-flex;\n  align-items: center;\n  gap: 7px;\n  font-size: 10px;\n  font-weight: 800;\n  letter-spacing: 2px;\n  color: var(--text-2);\n  text-transform: uppercase;\n}\n\n.gradient-text {\n  background: linear-gradient(105deg, #ff7085 0%, #ff2e4c 46%, #b00a29 100%);\n  -webkit-background-clip: text;\n  background-clip: text;\n  color: transparent;\n}\n\n.page-head, .dashboard-head {\n  display: flex;\n  align-items: flex-end;\n  justify-content: space-between;\n  gap: 16px;\n  margin: 0 0 22px;\n  flex-wrap: wrap;\n}\n\n.page-head h1, .dashboard-head h1 {\n  font: 900 clamp(34px, 7.5vw, 54px)/0.94 var(--font-display);\n  letter-spacing: 0.8px;\n  margin: 8px 0 6px;\n}\n\n.page-head p, .dashboard-head p {\n  color: var(--text-2);\n  font-size: 13px;\n  margin: 0;\n  line-height: 1.5;\n}\n\n.section-title {\n  margin: 28px 0 14px;\n  display: flex;\n  align-items: flex-end;\n  justify-content: space-between;\n  gap: 10px;\n  flex-wrap: wrap;\n}\n.section-title h2 {\n  font: 800 22px/1 var(--font-display);\n  letter-spacing: 1px;\n  margin: 4px 0 0;\n}\n\n/* Surfaces & Glass Cards */\n.panel {\n  background: linear-gradient(160deg, rgba(24, 24, 34, 0.92), rgba(14, 14, 20, 0.96));\n  border: 1px solid var(--border);\n  border-radius: var(--radius);\n  box-shadow: var(--shadow-card);\n}\n\n.panel-glass {\n  background: var(--glass);\n  backdrop-filter: blur(18px);\n  -webkit-backdrop-filter: blur(18px);\n  border: 1px solid var(--border-strong);\n  border-radius: var(--radius-lg);\n  box-shadow: var(--shadow-card);\n}\n\n/* Buttons */\n.button {\n  min-height: 44px;\n  padding: 0 18px;\n  display: inline-flex;\n  align-items: center;\n  justify-content: center;\n  gap: 8px;\n  border-radius: 10px;\n  text-decoration: none;\n  font-size: 12.5px;\n  font-weight: 700;\n  letter-spacing: 0.2px;\n  cursor: pointer;\n  border: 1px solid transparent;\n  font-family: inherit;\n  transition: transform 0.15s ease, filter 0.15s ease, background 0.15s ease, border-color 0.15s ease;\n}\n.button:active { transform: scale(0.98); }\n.button.sm { min-height: 36px; padding: 0 13px; font-size: 11.5px; gap: 6px; border-radius: 8px; }\n.button.primary {\n  color: #fff;\n  background: linear-gradient(115deg, #ff3b57 0%, #c80e31 100%);\n  box-shadow: var(--shadow-red), inset 0 1px 0 rgba(255, 255, 255, 0.22);\n}\n.button.primary:hover { filter: brightness(1.09); transform: translateY(-1px); }\n.button.secondary {\n  color: #e4e4ee;\n  background: rgba(255, 255, 255, 0.04);\n  border-color: var(--border-strong);\n}\n.button.secondary:hover { background: rgba(255, 255, 255, 0.08); border-color: rgba(255, 255, 255, 0.22); color: #fff; }\n.button.danger {\n  background: rgba(130, 20, 42, 0.55);\n  border-color: rgba(255, 64, 91, 0.45);\n  color: #ffd5dc;\n}\n.button.danger:hover { background: rgba(168, 22, 50, 0.78); color: #fff; }\n.button.active-rec {\n  background: linear-gradient(115deg, #ff2e4c, #a80826);\n  border-color: #ff8093;\n  color: #fff;\n  box-shadow: 0 0 22px rgba(255, 46, 76, 0.55);\n}\n.button.full { width: 100%; margin-top: 8px; }\n.button:disabled { opacity: 0.5; cursor: not-allowed; transform: none; }\n.button svg { width: 15px; height: 15px; flex-shrink: 0; }\n\n/* Badges & Chips */\n.rank-tag, .status-chip, .chip {\n  font-size: 9.5px;\n  font-weight: 800;\n  letter-spacing: 1.1px;\n  color: #ff8c9c;\n  border: 1px solid rgba(255, 46, 76, 0.36);\n  background: var(--crimson-soft);\n  padding: 5px 10px;\n  border-radius: 6px;\n  text-transform: uppercase;\n  display: inline-flex;\n  align-items: center;\n  gap: 5px;\n  white-space: nowrap;\n}\n.chip.green { color: #6ee7b7; border-color: rgba(52, 211, 153, 0.38); background: var(--emerald-soft); }\n.chip.gold { color: #fde68a; border-color: rgba(251, 191, 36, 0.38); background: var(--gold-soft); }\n.chip.muted { color: var(--text-2); border-color: var(--border-strong); background: rgba(255, 255, 255, 0.04); }\n\n/* Landing Page */\n.hero {\n  max-width: 860px;\n  margin: 24px auto 0;\n  text-align: center;\n}\n.hero h1 {\n  font: 900 clamp(46px, 11vw, 88px)/0.9 var(--font-display);\n  letter-spacing: 1px;\n  margin: 16px 0 14px;\n}\n.hero-copy {\n  max-width: 540px;\n  margin: 0 auto;\n  color: var(--text-2);\n  font-size: 15px;\n  line-height: 1.75;\n}\n.hero-actions {\n  display: flex;\n  justify-content: center;\n  gap: 12px;\n  margin: 26px 0 38px;\n  flex-wrap: wrap;\n}\n.hero-showcase {\n  display: grid;\n  grid-template-columns: 1.1fr 0.9fr;\n  gap: 16px;\n  text-align: left;\n  margin-bottom: 28px;\n}\n.showcase-card { padding: 20px; }\n.demo-chat { display: flex; flex-direction: column; gap: 10px; margin-top: 12px; }\n.demo-bubble {\n  padding: 10px 13px;\n  border-radius: 12px;\n  font-size: 12.5px;\n  line-height: 1.5;\n}\n.demo-bubble.u {\n  align-self: flex-end;\n  background: rgba(255, 46, 76, 0.16);\n  border: 1px solid rgba(255, 46, 76, 0.34);\n  color: #fff;\n}\n.demo-bubble.a {\n  align-self: flex-start;\n  background: rgba(255, 255, 255, 0.04);\n  border: 1px solid var(--border);\n  color: #e2e2ec;\n}\n.pillar-grid {\n  display: grid;\n  grid-template-columns: repeat(3, 1fr);\n  gap: 14px;\n  text-align: left;\n}\n.pillar-card { padding: 18px; }\n.pillar-card h3 { font: 800 18px var(--font-display); letter-spacing: 0.8px; margin: 10px 0 6px; }\n.pillar-card p { margin: 0; font-size: 12.5px; color: var(--text-2); line-height: 1.55; }\n\n/* Player Level & XP */\n.player-card { padding: 20px 22px; margin-bottom: 18px; }\n.player-card-top { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }\n.player-level-row { display: flex; align-items: center; gap: 18px; padding: 18px 0; }\n.level-orb {\n  width: 74px;\n  height: 74px;\n  flex: 0 0 74px;\n  border-radius: 50%;\n  display: flex;\n  flex-direction: column;\n  align-items: center;\n  justify-content: center;\n  background: radial-gradient(circle at 30% 25%, #4a1423 0%, #170d14 68%);\n  border: 2px solid var(--crimson);\n  box-shadow: 0 0 0 5px rgba(255, 46, 76, 0.12), 0 0 28px rgba(255, 46, 76, 0.28);\n}\n.level-orb span { font: 900 32px/0.88 var(--font-display); color: #fff; }\n.level-orb small { font-size: 8px; letter-spacing: 2px; color: #ff8596; margin-top: 3px; font-weight: 800; }\n.level-info { flex: 1; min-width: 0; }\n.level-info h2 { font: 800 24px/1 var(--font-display); letter-spacing: 1px; margin: 0; }\n.level-info p { font-size: 12px; color: var(--muted); margin: 4px 0 0; }\n.xp-track {\n  height: 8px;\n  border-radius: 999px;\n  background: rgba(255, 255, 255, 0.08);\n  overflow: hidden;\n  margin-top: 10px;\n}\n.xp-track i {\n  display: block;\n  height: 100%;\n  background: linear-gradient(90deg, #ff6b81, #ff2e4c, #c80e31);\n  border-radius: 999px;\n  box-shadow: 0 0 12px rgba(255, 46, 76, 0.45);\n  transition: width 0.4s cubic-bezier(0.22, 1, 0.36, 1);\n}\n.xp-track.green i {\n  background: linear-gradient(90deg, #34d399, #10b981);\n  box-shadow: 0 0 10px rgba(52, 211, 153, 0.38);\n}\n.player-metrics {\n  border-top: 1px solid var(--border);\n  padding-top: 15px;\n  display: grid;\n  grid-template-columns: repeat(4, 1fr);\n  gap: 12px;\n}\n.player-metrics > div { display: flex; flex-direction: column; gap: 3px; }\n.player-metrics strong { font: 800 22px var(--font-display); letter-spacing: 0.4px; }\n.player-metrics span { font-size: 9.5px; letter-spacing: 1px; color: var(--muted); font-weight: 700; }\n\n/* ============================================================================\n   FLAGSHIP AI SENPAI CONSOLE\n   ============================================================================ */\n.senpai-console {\n  padding: 20px;\n  margin-bottom: 20px;\n  border: 1px solid var(--border-red);\n  box-shadow: 0 22px 60px rgba(0, 0, 0, 0.56), 0 0 40px rgba(255, 46, 76, 0.08), inset 0 1px 0 rgba(255, 255, 255, 0.07);\n}\n.senpai-header {\n  display: flex;\n  align-items: center;\n  justify-content: space-between;\n  gap: 12px;\n  flex-wrap: wrap;\n  padding-bottom: 14px;\n  border-bottom: 1px solid var(--border);\n  margin-bottom: 14px;\n}\n.senpai-brand { display: flex; align-items: center; gap: 12px; }\n.senpai-avatar {\n  width: 44px;\n  height: 44px;\n  flex: 0 0 44px;\n  display: grid;\n  place-items: center;\n  border-radius: 12px;\n  background: linear-gradient(145deg, #421220, #160e16);\n  border: 1px solid rgba(255, 46, 76, 0.65);\n  color: #ff8093;\n  font: 900 17px var(--font-display);\n  box-shadow: 0 0 18px rgba(255, 46, 76, 0.25);\n}\n.senpai-title { margin: 2px 0 0; font: 900 24px/1 var(--font-display); letter-spacing: 1px; }\n\n.quick-prompts {\n  display: flex;\n  gap: 8px;\n  overflow-x: auto;\n  padding-bottom: 6px;\n  margin-bottom: 12px;\n  scrollbar-width: none;\n}\n.quick-prompts::-webkit-scrollbar { display: none; }\n\n.prompt-chip {\n  flex: 0 0 auto;\n  border: 1px solid var(--border-strong);\n  background: rgba(255, 255, 255, 0.035);\n  color: #dcdce8;\n  font-size: 11.5px;\n  font-weight: 600;\n  padding: 7px 13px;\n  border-radius: 999px;\n  cursor: pointer;\n  transition: border-color 0.15s, background 0.15s, color 0.15s;\n}\n.prompt-chip:hover {\n  border-color: rgba(255, 46, 76, 0.6);\n  background: rgba(255, 46, 76, 0.12);\n  color: #fff;\n}\n\n.chat-box {\n  display: flex;\n  flex-direction: column;\n  gap: 12px;\n  min-height: 220px;\n  max-height: 430px;\n  overflow-y: auto;\n  padding: 16px;\n  background: rgba(6, 6, 10, 0.85);\n  border: 1px solid var(--border);\n  border-radius: 14px;\n  margin-bottom: 14px;\n  scroll-behavior: smooth;\n}\n.senpai-fullscreen .chat-box { max-height: 54dvh; min-height: 280px; }\n\n.msg-wrap {\n  display: flex;\n  flex-direction: column;\n  max-width: 88%;\n  gap: 4px;\n  animation: rq-fade-up 0.2s ease-out;\n}\n@keyframes rq-fade-up {\n  from { opacity: 0; transform: translateY(5px); }\n  to { opacity: 1; transform: translateY(0); }\n}\n.msg-wrap.user { align-self: flex-end; align-items: flex-end; }\n.msg-wrap.ai { align-self: flex-start; align-items: flex-start; }\n\n.msg-meta {\n  font-size: 10px;\n  font-weight: 700;\n  letter-spacing: 0.8px;\n  text-transform: uppercase;\n  color: var(--muted);\n  padding: 0 4px;\n}\n\n.msg {\n  padding: 12px 15px;\n  border-radius: 14px;\n  font-size: 13.5px;\n  line-height: 1.6;\n  word-wrap: break-word;\n  overflow-wrap: anywhere;\n}\n.msg.user {\n  background: linear-gradient(135deg, rgba(255, 46, 76, 0.24), rgba(168, 12, 42, 0.26));\n  border: 1px solid rgba(255, 46, 76, 0.42);\n  border-bottom-right-radius: 4px;\n  color: #fff;\n}\n.msg.ai {\n  background: #14141e;\n  border: 1px solid var(--border-strong);\n  border-bottom-left-radius: 4px;\n  color: #e8e8f2;\n}\n.msg.error {\n  background: rgba(120, 18, 36, 0.32);\n  border-color: rgba(255, 46, 76, 0.55);\n  color: #ffb8c3;\n}\n.msg p { margin: 0 0 8px; }\n.msg p:last-child { margin-bottom: 0; }\n.msg ul { margin: 6px 0 8px 18px; padding: 0; }\n.msg li { margin-bottom: 4px; }\n.msg code {\n  background: rgba(255, 255, 255, 0.08);\n  padding: 1px 5px;\n  border-radius: 4px;\n  font-size: 12px;\n}\n\n/* Animated Typing Indicator */\n.typing-dots { display: inline-flex; align-items: center; gap: 5px; padding: 4px 2px; }\n.typing-dots i {\n  width: 6px;\n  height: 6px;\n  border-radius: 50%;\n  background: #ff6b81;\n  animation: rq-bounce 1.2s infinite ease-in-out;\n}\n.typing-dots i:nth-child(2) { animation-delay: 0.16s; }\n.typing-dots i:nth-child(3) { animation-delay: 0.32s; }\n@keyframes rq-bounce {\n  0%, 80%, 100% { transform: scale(0.6); opacity: 0.4; }\n  40% { transform: scale(1); opacity: 1; }\n}\n\n/* Message Composer */\n.composer-shell {\n  background: #0b0b12;\n  border: 1px solid var(--border-strong);\n  border-radius: 14px;\n  padding: 10px 10px 8px;\n  transition: border-color 0.18s ease, box-shadow 0.18s ease;\n}\n.composer-shell:focus-within {\n  border-color: rgba(255, 46, 76, 0.65);\n  box-shadow: 0 0 0 3px rgba(255, 46, 76, 0.14);\n}\n.senpai-input-bar {\n  display: flex;\n  gap: 8px;\n  align-items: flex-end;\n}\n.senpai-input-bar textarea {\n  margin: 0;\n  border: 0;\n  background: transparent;\n  padding: 6px 8px;\n  min-height: 44px;\n  max-height: 150px;\n  flex: 1;\n  font-size: 14px;\n  line-height: 1.5;\n  color: #fff;\n  resize: none;\n  box-shadow: none;\n}\n.senpai-input-bar textarea:focus { box-shadow: none; border: 0; outline: none; }\n\n.tool-btn-row {\n  display: flex;\n  gap: 8px;\n  flex-wrap: wrap;\n  margin-top: 10px;\n  padding-top: 9px;\n  border-top: 1px solid var(--border);\n  align-items: center;\n  justify-content: space-between;\n}\n\n.status-hint {\n  font-size: 11.5px;\n  color: #b4b4c4;\n  margin-top: 8px;\n  min-height: 16px;\n}\n\n.disclaimer {\n  font-size: 11px;\n  color: var(--muted);\n  line-height: 1.5;\n  padding: 10px 12px;\n  border-radius: 10px;\n  border: 1px solid var(--border);\n  background: rgba(255, 255, 255, 0.02);\n  margin-top: 14px;\n}\n\n/* Structured Workout Preview Drawer */\n.preview-drawer {\n  margin-top: 16px;\n  padding: 18px;\n  border-radius: 14px;\n  border: 1px solid rgba(255, 46, 76, 0.55);\n  background: linear-gradient(160deg, rgba(36, 14, 22, 0.65), rgba(14, 14, 20, 0.96));\n  box-shadow: 0 14px 40px rgba(0, 0, 0, 0.45);\n}\n.preview-drawer h3 { margin: 2px 0 0; font: 800 22px var(--font-display); letter-spacing: 0.7px; }\n.missing-alert {\n  padding: 10px 12px;\n  border-radius: 8px;\n  border: 1px solid rgba(251, 191, 36, 0.42);\n  background: rgba(251, 191, 36, 0.1);\n  color: #fde68a;\n  font-size: 12px;\n  margin: 12px 0;\n}\n.preview-ex-item {\n  padding: 13px;\n  border-radius: 10px;\n  background: rgba(8, 8, 13, 0.86);\n  border: 1px solid var(--border);\n  margin-bottom: 10px;\n}\n.preview-set-grid {\n  display: grid;\n  grid-template-columns: 34px repeat(4, 1fr) 32px;\n  gap: 6px;\n  align-items: center;\n  margin-top: 6px;\n}\n.preview-set-grid input {\n  min-height: 36px;\n  padding: 5px 8px;\n  font-size: 12px;\n  margin-bottom: 0;\n}\n\n/* Camera Assistant Drawer */\n.camera-drawer {\n  margin-top: 16px;\n  padding: 18px;\n  border-radius: 14px;\n  border: 1px solid var(--border-strong);\n  background: #0d0d14;\n}\n.camera-stage {\n  position: relative;\n  width: 100%;\n  max-width: 480px;\n  margin: 12px auto;\n  border-radius: 12px;\n  overflow: hidden;\n  background: #040407;\n  border: 1px solid var(--border-strong);\n  aspect-ratio: 4/3;\n}\n.camera-stage video, .camera-stage canvas {\n  position: absolute;\n  inset: 0;\n  width: 100%;\n  height: 100%;\n  object-fit: cover;\n}\n.camera-hud { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 10px 0 0; }\n.camera-hud-box {\n  padding: 10px;\n  border-radius: 10px;\n  background: #14141e;\n  border: 1px solid var(--border);\n  text-align: center;\n}\n.camera-hud-box span { display: block; font-size: 9px; color: var(--muted); text-transform: uppercase; letter-spacing: 1px; font-weight: 700; }\n.camera-hud-box strong { display: block; font: 800 22px var(--font-display); margin-top: 3px; color: #fff; }\n\n/* Feature Hub Cards */\n.feature-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }\n.feature-card {\n  padding: 18px;\n  min-height: 124px;\n  text-decoration: none;\n  color: inherit;\n  display: flex;\n  flex-direction: column;\n  justify-content: space-between;\n  transition: transform 0.18s ease, border-color 0.18s ease;\n}\n.feature-card:hover { transform: translateY(-2px); border-color: var(--border-red); }\n.feature-card h3 { font: 800 19px var(--font-display); letter-spacing: 0.9px; margin: 10px 0 4px; }\n.feature-card p { font-size: 12px; line-height: 1.5; color: var(--text-2); margin: 0 0 12px; }\n.feature-icon-box {\n  width: 36px;\n  height: 36px;\n  border-radius: 9px;\n  display: grid;\n  place-items: center;\n  background: var(--crimson-soft);\n  border: 1px solid rgba(255, 46, 76, 0.3);\n  color: #ff6479;\n}\n.feature-icon-box svg { width: 18px; height: 18px; }\n\n/* Forms & Auth */\n.auth-wrap { width: min(100%, 440px); margin: 18px auto; }\n.auth-heading { text-align: center; margin-bottom: 24px; }\n.auth-heading h1 { font: 900 clamp(44px, 10vw, 62px)/0.92 var(--font-display); margin: 12px 0 8px; }\n.auth-heading p { color: var(--text-2); font-size: 13.5px; margin: 0; }\n.auth-form, .form-panel { padding: 22px; }\n\nlabel { display: block; color: #d2d2de; font-size: 11.5px; font-weight: 700; margin: 0 0 7px; }\ninput[type="text"], input[type="email"], input[type="password"], input[type="number"], input[type="datetime-local"], select, textarea {\n  width: 100%;\n  min-height: 44px;\n  border-radius: 9px;\n  border: 1px solid var(--border-strong);\n  background: #0a0a11;\n  color: #fff;\n  padding: 10px 13px;\n  font: 13.5px var(--font-sans);\n  outline: none;\n  margin-bottom: 14px;\n  transition: border-color 0.16s ease, box-shadow 0.16s ease;\n}\ntextarea { min-height: 82px; resize: vertical; }\ninput:focus, select:focus, textarea:focus {\n  border-color: var(--crimson);\n  box-shadow: 0 0 0 3px rgba(255, 46, 76, 0.16);\n}\n.form-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }\n.form-grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }\n.form-switch { text-align: center; color: var(--muted); font-size: 12.5px; margin: 18px 0 0; }\n.form-switch a { color: #ff6b81; text-decoration: none; font-weight: 700; }\n\n/* Flash Messages */\n.flash-stack { display: grid; gap: 8px; margin-bottom: 18px; }\n.flash {\n  padding: 12px 15px;\n  border-radius: 10px;\n  font-size: 12.5px;\n  font-weight: 500;\n  border: 1px solid var(--border-strong);\n  background: var(--surface);\n}\n.flash.error { border-color: rgba(255, 46, 76, 0.55); color: #ffb3be; background: rgba(120, 18, 36, 0.34); }\n.flash.success { border-color: rgba(52, 211, 153, 0.45); color: #a7f3d0; background: rgba(16, 78, 56, 0.32); }\n.flash.info { color: #d6d6e2; }\n\n/* Lists, Filters, Cards */\n.stack { display: grid; gap: 12px; }\n.row-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }\n.filter-tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; }\n.filter-tab {\n  padding: 8px 15px;\n  border-radius: 999px;\n  text-decoration: none;\n  font-size: 12px;\n  font-weight: 700;\n  color: var(--text-2);\n  background: rgba(255, 255, 255, 0.03);\n  border: 1px solid var(--border);\n  transition: all 0.15s ease;\n}\n.filter-tab.active, .filter-tab:hover {\n  color: #fff;\n  border-color: rgba(255, 46, 76, 0.55);\n  background: var(--crimson-soft);\n}\n\n.workout-card { padding: 17px 19px; display: flex; flex-direction: column; gap: 10px; }\n.workout-card h3 { margin: 0; font: 800 21px var(--font-display); letter-spacing: 0.6px; }\n.workout-card h3 a { color: #fff; text-decoration: none; }\n.workout-card h3 a:hover { color: #ff6b81; }\n.meta-row { display: flex; flex-wrap: wrap; gap: 10px; font-size: 12px; color: var(--muted); align-items: center; }\n.meta-row strong { color: #e8e8f2; }\n\n.empty-state { padding: 34px 20px; text-align: center; }\n.empty-state h3 { font: 800 23px var(--font-display); margin: 8px 0 6px; letter-spacing: 0.6px; }\n.empty-state p { color: var(--text-2); font-size: 13px; margin: 0 auto 18px; max-width: 440px; }\n\n/* Manual Workout Builder */\n.exercise-block {\n  padding: 16px;\n  border: 1px solid var(--border-strong);\n  border-radius: 12px;\n  background: rgba(9, 9, 14, 0.78);\n  margin-bottom: 14px;\n}\n.exercise-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; }\n.set-row { display: grid; grid-template-columns: 36px repeat(4, 1fr) 36px; gap: 8px; align-items: end; margin-bottom: 8px; }\n.set-num {\n  height: 40px;\n  display: grid;\n  place-items: center;\n  background: rgba(255, 46, 76, 0.12);\n  border: 1px solid rgba(255, 46, 76, 0.25);\n  border-radius: 8px;\n  font-size: 11px;\n  font-weight: 800;\n  color: #ff8093;\n  margin-bottom: 14px;\n}\n.set-row input { min-height: 40px; padding: 6px 8px; font-size: 12.5px; }\n.icon-btn {\n  width: 36px;\n  height: 40px;\n  border-radius: 8px;\n  border: 1px solid rgba(255, 64, 91, 0.35);\n  background: rgba(120, 18, 36, 0.36);\n  color: #ff8c9c;\n  cursor: pointer;\n  font-weight: 800;\n  margin-bottom: 14px;\n}\n.icon-btn:hover { background: rgba(168, 22, 50, 0.65); color: #fff; }\n.volume-banner {\n  padding: 13px 16px;\n  border-radius: 10px;\n  background: rgba(255, 46, 76, 0.08);\n  border: 1px solid rgba(255, 46, 76, 0.28);\n  display: flex;\n  justify-content: space-between;\n  align-items: center;\n  font-size: 12.5px;\n  margin: 14px 0;\n  flex-wrap: wrap;\n  gap: 8px;\n}\n.volume-banner strong { color: #ff6b81; font-size: 16px; }\n\n/* Tables */\n.table-wrap { overflow-x: auto; }\ntable { width: 100%; border-collapse: collapse; font-size: 12.5px; }\nth, td { padding: 11px 12px; text-align: left; border-bottom: 1px solid var(--border); }\nth { font-size: 10px; letter-spacing: 1.1px; text-transform: uppercase; color: var(--muted); font-weight: 800; }\ntr:last-child td { border-bottom: 0; }\n\n/* Statistics & Charts */\n.kpi-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-bottom: 18px; }\n.kpi-card { padding: 17px; }\n.kpi-card span { display: block; font-size: 10px; letter-spacing: 1.2px; color: var(--muted); text-transform: uppercase; font-weight: 800; }\n.kpi-card strong { display: block; font: 900 30px/1.05 var(--font-display); margin-top: 6px; color: #fff; }\n.kpi-card small { display: block; font-size: 11px; color: var(--text-2); margin-top: 4px; }\n.chart-panel { padding: 19px; margin-bottom: 16px; }\n.chart-panel h3 { font: 800 18px var(--font-display); letter-spacing: 0.9px; margin: 0 0 12px; }\n.bar-chart { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 8px; align-items: end; height: 156px; padding-top: 18px; }\n.bar-col { display: flex; flex-direction: column; align-items: center; gap: 6px; height: 100%; justify-content: flex-end; }\n.bar-val { font-size: 10.5px; color: #d6d6e2; font-weight: 700; }\n.bar-fill {\n  width: 100%;\n  max-width: 42px;\n  min-height: 4px;\n  border-radius: 7px 7px 3px 3px;\n  background: linear-gradient(180deg, #ff4b64 0%, #9c0a26 100%);\n  box-shadow: 0 4px 14px rgba(255, 46, 76, 0.24);\n}\n.bar-lbl { font-size: 10px; color: var(--muted); text-align: center; white-space: nowrap; }\n.dist-bar { display: flex; height: 12px; border-radius: 999px; overflow: hidden; background: rgba(255, 255, 255, 0.06); margin: 10px 0 12px; }\n.dist-gym { background: var(--crimson); }\n.dist-bw { background: var(--gold); }\n.dist-cardio { background: var(--emerald); }\n\n/* Achievements */\n.ach-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }\n.ach-card { padding: 17px; display: flex; gap: 14px; align-items: flex-start; }\n.ach-card.locked { opacity: 0.76; }\n.ach-icon {\n  width: 46px;\n  height: 46px;\n  flex: 0 0 46px;\n  border-radius: 12px;\n  display: grid;\n  place-items: center;\n  font-size: 20px;\n  background: rgba(255, 255, 255, 0.04);\n  border: 1px solid var(--border-strong);\n  color: var(--muted);\n}\n.ach-card.unlocked .ach-icon {\n  background: linear-gradient(145deg, #421220, #170e16);\n  border-color: rgba(255, 46, 76, 0.65);\n  color: #ff8093;\n  box-shadow: 0 0 18px rgba(255, 46, 76, 0.22);\n}\n.ach-body { flex: 1; min-width: 0; }\n.ach-body h3 { margin: 0 0 4px; font: 800 18px var(--font-display); letter-spacing: 0.5px; }\n.ach-body p { margin: 0; font-size: 12px; color: var(--text-2); line-height: 1.45; }\n\n/* Privacy & Error */\n.privacy-wrap { max-width: 740px; margin: 0 auto; }\n.privacy-panel, .delete-panel { padding: 22px; margin-top: 16px; }\n.delete-panel { border-color: rgba(255, 46, 76, 0.42); }\n.privacy-panel h2, .delete-panel h2 { font: 800 20px var(--font-display); letter-spacing: 0.7px; margin: 18px 0 6px; }\n.privacy-panel h2:first-child, .delete-panel h2:first-child { margin-top: 0; }\n.privacy-panel p { color: var(--text-2); font-size: 12.5px; line-height: 1.7; margin: 0; }\n.error-state { max-width: 480px; margin: 48px auto; padding: 34px; text-align: center; }\n.error-state h1 { font: 900 72px/0.9 var(--font-display); margin: 14px 0; color: var(--crimson); }\n.error-state p { color: var(--text-2); font-size: 13.5px; margin-bottom: 24px; }\n\n/* Responsive Mobile-First Overrides */\n@media (max-width: 820px) {\n  .desktop-nav { display: none; }\n  .mobile-nav { display: grid; }\n  .hero-showcase, .pillar-grid { grid-template-columns: 1fr; }\n}\n\n@media (max-width: 680px) {\n  .page { padding: 16px 0 96px; }\n  .senpai-console { padding: 14px; }\n  .chat-box { padding: 12px; min-height: 200px; max-height: 46dvh; }\n  .msg-wrap { max-width: 94%; }\n  .player-metrics { grid-template-columns: repeat(2, 1fr); }\n  .kpi-grid { grid-template-columns: repeat(2, 1fr); }\n  .ach-grid, .feature-grid, .form-grid, .form-grid-3 { grid-template-columns: 1fr; }\n  .set-row, .preview-set-grid { grid-template-columns: 30px repeat(2, 1fr) 32px; }\n  .camera-hud { grid-template-columns: 1fr; }\n  .user-pill span:last-child { max-width: 84px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }\n}\n', 'js/app.js': '\n// RepQuest client script: PWA SW, AI Senpai chat (rich formatting, typing state,\n// mobile keyboard handling), Voice Input, Camera Pose Assistant, Structured Workout\n// Preview with live volume calc, Manual Workout Builder, and Stats Charts.\nif ("serviceWorker" in navigator) {\n  window.addEventListener("load", () => {\n    navigator.serviceWorker.register("/sw.js").catch((err) => {\n      console.warn("Service worker registration failed:", err);\n    });\n  });\n}\n\ndocument.addEventListener("DOMContentLoaded", () => {\n  document.querySelectorAll("form[data-confirm]").forEach((form) => {\n    form.addEventListener("submit", (e) => {\n      const msg = form.getAttribute("data-confirm") || "Are you sure?";\n      if (!window.confirm(msg)) {\n        e.preventDefault();\n      }\n    });\n  });\n\n  document.querySelectorAll("form[data-loading]").forEach((form) => {\n    form.addEventListener("submit", () => {\n      const btn = form.querySelector(\'button[type="submit"]\');\n      if (btn && !btn.disabled) {\n        btn.disabled = true;\n        btn.dataset.originalText = btn.textContent;\n        btn.textContent = "Saving...";\n      }\n    });\n  });\n\n  const builder = document.getElementById("workout-builder");\n  if (builder) {\n    initWorkoutBuilder(builder);\n  }\n\n  const exSelect = document.getElementById("exercise-progress-select");\n  if (exSelect) {\n    initExerciseProgressChart(exSelect);\n  }\n\n  const senpaiRoot = document.getElementById("senpai-console");\n  if (senpaiRoot) {\n    initSenpaiExperience(senpaiRoot);\n  }\n});\n\nfunction escapeHtml(str) {\n  return String(str == null ? "" : str)\n    .replace(/&/g, "&amp;")\n    .replace(/</g, "&lt;")\n    .replace(/>/g, "&gt;")\n    .replace(/"/g, "&quot;")\n    .replace(/\'/g, "&#39;");\n}\n\n// Safely format AI replies (escaped first, then bold, inline code, bullet lists, paragraphs)\nfunction formatAssistantText(raw) {\n  const safe = escapeHtml(raw || "");\n  const lines = safe.split(/\\r?\\n/);\n  let html = "";\n  let inList = false;\n\n  function inlineFmt(line) {\n    return line\n      .replace(/`([^`]+)`/g, "<code>$1</code>")\n      .replace(/\\*\\*([^*]+)\\*\\*/g, "<strong>$1</strong>");\n  }\n\n  for (let i = 0; i < lines.length; i++) {\n    const trimmed = lines[i].trim();\n    if (/^[-*•]\\s+/.test(trimmed)) {\n      if (!inList) {\n        html += "<ul>";\n        inList = true;\n      }\n      html += "<li>" + inlineFmt(trimmed.replace(/^[-*•]\\s+/, "")) + "</li>";\n    } else {\n      if (inList) {\n        html += "</ul>";\n        inList = false;\n      }\n      if (trimmed) {\n        html += "<p>" + inlineFmt(trimmed) + "</p>";\n      }\n    }\n  }\n  if (inList) html += "</ul>";\n  return html || "<p></p>";\n}\n\nfunction initSenpaiExperience(root) {\n  const chatBox = document.getElementById("senpai-chat-box");\n  const form = document.getElementById("senpai-form");\n  const input = document.getElementById("senpai-prompt");\n  const submitBtn = document.getElementById("senpai-submit");\n  const micBtn = document.getElementById("senpai-mic-btn");\n  const camToggleBtn = document.getElementById("senpai-cam-toggle");\n  const statusEl = document.getElementById("senpai-status");\n  const previewDrawer = document.getElementById("workout-preview-drawer");\n  const csrfInput = form ? form.querySelector(\'input[name="csrf_token"]\') : null;\n  const csrfToken = csrfInput ? csrfInput.value : "";\n\n  // Format any server-rendered assistant messages cleanly\n  if (chatBox) {\n    chatBox.querySelectorAll(".msg.ai[data-raw]").forEach((el) => {\n      el.innerHTML = formatAssistantText(el.getAttribute("data-raw") || el.textContent);\n    });\n    chatBox.scrollTop = chatBox.scrollHeight;\n  }\n\n  function setStatus(text) {\n    if (statusEl) statusEl.textContent = text || "";\n  }\n\n  function scrollChatToBottom() {\n    if (chatBox) {\n      chatBox.scrollTo({ top: chatBox.scrollHeight, behavior: "smooth" });\n    }\n  }\n\n  function appendMessage(role, text, isError) {\n    const wrap = document.createElement("div");\n    wrap.className = "msg-wrap " + (role === "user" ? "user" : "ai");\n\n    const meta = document.createElement("span");\n    meta.className = "msg-meta";\n    meta.textContent = role === "user" ? "You" : "AI Senpai";\n\n    const bubble = document.createElement("div");\n    bubble.className = "msg " + (role === "user" ? "user" : "ai") + (isError ? " error" : "");\n    if (role === "user") {\n      bubble.textContent = text;\n    } else if (text === "__TYPING__") {\n      bubble.innerHTML = \'<span class="typing-dots" aria-label="AI Senpai is thinking"><i></i><i></i><i></i></span>\';\n    } else {\n      bubble.innerHTML = formatAssistantText(text);\n    }\n\n    wrap.appendChild(meta);\n    wrap.appendChild(bubble);\n    chatBox.appendChild(wrap);\n    scrollChatToBottom();\n    return bubble;\n  }\n\n  // Auto-resize composer textarea & Enter-to-send on desktop\n  if (input) {\n    const autoResize = () => {\n      input.style.height = "auto";\n      input.style.height = Math.min(input.scrollHeight, 150) + "px";\n    };\n    input.addEventListener("input", autoResize);\n    input.addEventListener("keydown", (e) => {\n      if (e.key === "Enter" && !e.shiftKey && window.innerWidth > 760) {\n        e.preventDefault();\n        if (form && !submitBtn.disabled) form.requestSubmit();\n      }\n    });\n    // Mobile keyboard handling: keep chat scrolled & composer in view\n    input.addEventListener("focus", () => {\n      setTimeout(() => {\n        scrollChatToBottom();\n        input.scrollIntoView({ behavior: "smooth", block: "nearest" });\n      }, 260);\n    });\n  }\n\n  if (window.visualViewport) {\n    window.visualViewport.addEventListener("resize", () => {\n      if (document.activeElement === input) {\n        scrollChatToBottom();\n      }\n    });\n  }\n\n  root.querySelectorAll(".prompt-chip").forEach((chip) => {\n    chip.addEventListener("click", () => {\n      if (input) {\n        input.value = chip.getAttribute("data-prompt") || chip.textContent;\n        input.dispatchEvent(new Event("input"));\n        input.focus();\n      }\n    });\n  });\n\n  // ---------------------------------------------------------------------------\n  // 1. Voice Input (Web Speech API with explicit text-input fallback)\n  // ---------------------------------------------------------------------------\n  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;\n  let recognition = null;\n  let isListening = false;\n\n  if (micBtn) {\n    if (!SpeechRec) {\n      micBtn.title = "Voice input is not supported in this browser. Type your workout instead.";\n      micBtn.addEventListener("click", () => {\n        setStatus("Voice input is not supported in this browser. Please type your workout below.");\n        if (input) input.focus();\n      });\n    } else {\n      recognition = new SpeechRec();\n      recognition.lang = "en-US";\n      recognition.interimResults = true;\n      recognition.continuous = false;\n\n      recognition.onstart = () => {\n        isListening = true;\n        micBtn.classList.add("active-rec");\n        micBtn.textContent = "Stop Mic";\n        setStatus("Listening... describe your workout clearly. You will review it before saving.");\n      };\n\n      recognition.onresult = (event) => {\n        let transcript = "";\n        for (let i = 0; i < event.results.length; i++) {\n          transcript += event.results[i][0].transcript;\n        }\n        if (input) {\n          input.value = transcript.trim();\n          input.dispatchEvent(new Event("input"));\n        }\n      };\n\n      recognition.onerror = (event) => {\n        setStatus("Voice input unavailable (" + (event.error || "permission denied") + "). You can type your workout instead.");\n      };\n\n      recognition.onend = () => {\n        isListening = false;\n        micBtn.classList.remove("active-rec");\n        micBtn.innerHTML = \'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg><span>Voice</span>\';\n        if (input && input.value.trim()) {\n          setStatus("Voice captured. Review the text and tap Send to preview your workout before saving.");\n        }\n      };\n\n      micBtn.addEventListener("click", () => {\n        if (isListening) {\n          recognition.stop();\n        } else {\n          try {\n            recognition.start();\n          } catch (e) {\n            setStatus("Could not start microphone. Please type your workout instead.");\n          }\n        }\n      });\n    }\n  }\n\n  // ---------------------------------------------------------------------------\n  // 2. Structured Workout Preview & Confirmation Drawer (with live volume calc)\n  // ---------------------------------------------------------------------------\n  let activePreview = null;\n\n  function renderWorkoutPreview(preview) {\n    if (!previewDrawer) return;\n    activePreview = preview;\n    if (!preview) {\n      previewDrawer.hidden = true;\n      previewDrawer.innerHTML = "";\n      return;\n    }\n\n    const missingHtml = (preview.missing_fields && preview.missing_fields.length)\n      ? \'<div class="missing-alert"><strong>Missing info detected (not invented):</strong> \' +\n        preview.missing_fields.map(escapeHtml).join(" · ") +\n        " — fill in or adjust below before saving.</div>"\n      : "";\n\n    let exHtml = "";\n    (preview.exercises || []).forEach((ex, exIdx) => {\n      let setsHtml = "";\n      (ex.sets || []).forEach((s, sIdx) => {\n        setsHtml +=\n          \'<div class="preview-set-grid" data-ex="\' + exIdx + \'" data-set="\' + sIdx + \'">\' +\n            \'<span class="chip">#\' + (sIdx + 1) + \'</span>\' +\n            \'<input type="number" min="0" max="5000" step="1" class="pv-reps" value="\' + (s.reps || 0) + \'" placeholder="Reps" title="Reps">\' +\n            \'<input type="number" min="0" max="2000" step="0.5" class="pv-weight" value="\' + (s.weight_kg || 0) + \'" placeholder="kg" title="Weight (kg)">\' +\n            \'<input type="number" min="0" max="500" step="0.05" class="pv-dist" value="\' + (s.distance_km || 0) + \'" placeholder="km" title="Distance (km)">\' +\n            \'<input type="number" min="0" max="86400" step="5" class="pv-dur" value="\' + (s.duration_seconds || 0) + \'" placeholder="sec" title="Duration (sec)">\' +\n            \'<button type="button" class="icon-btn pv-rm-set" style="margin:0;height:36px;width:32px" title="Remove set">×</button>\' +\n          "</div>";\n      });\n      exHtml +=\n        \'<div class="preview-ex-item" data-ex-idx="\' + exIdx + \'">\' +\n          \'<div class="form-grid-3">\' +\n            \'<div><label>Exercise</label><input type="text" class="pv-ex-name" value="\' + escapeHtml(ex.name) + \'" maxlength="80" style="margin-bottom:6px"></div>\' +\n            \'<div><label>Category</label><select class="pv-ex-cat" style="margin-bottom:6px">\' +\n              \'<option value="gym"\' + (ex.category === "gym" ? " selected" : "") + \'>Gym</option>\' +\n              \'<option value="bodyweight"\' + (ex.category === "bodyweight" ? " selected" : "") + \'>Bodyweight</option>\' +\n              \'<option value="cardio"\' + (ex.category === "cardio" ? " selected" : "") + \'>Cardio</option>\' +\n            \'</select></div>\' +\n            \'<div><label>Rest (sec)</label><input type="number" class="pv-ex-rest" min="0" max="1800" value="\' + (ex.rest_seconds || 60) + \'" style="margin-bottom:6px"></div>\' +\n          \'</div>\' +\n          \'<div style="font-size:10px;color:#8e8e9c;margin-bottom:4px">Set · Reps · Weight (kg) · Dist (km) · Dur (sec)</div>\' +\n          \'<div class="pv-sets-wrap">\' + setsHtml + \'</div>\' +\n          \'<div class="row-between" style="margin-top:8px">\' +\n            \'<button type="button" class="button sm secondary pv-add-set">+ Add Set</button>\' +\n            \'<button type="button" class="button sm danger pv-rm-ex">Remove Exercise</button>\' +\n          \'</div>\' +\n        "</div>";\n    });\n\n    previewDrawer.hidden = false;\n    previewDrawer.innerHTML =\n      \'<div class="row-between">\' +\n        \'<div><span class="eyebrow"><span class="pulse"></span> WORKOUT PREVIEW · CONFIRM BEFORE SAVING</span><h3>\' + escapeHtml(preview.title || "Workout Session") + \'</h3></div>\' +\n        \'<span class="chip green">Est. +\' + (preview.estimated_xp || 50) + \' XP</span>\' +\n      \'</div>\' +\n      missingHtml +\n      \'<div class="form-grid" style="margin-top:12px">\' +\n        \'<div><label>Workout Title</label><input id="pv-title" type="text" maxlength="80" value="\' + escapeHtml(preview.title || "Workout") + \'"></div>\' +\n        \'<div><label>Category</label><select id="pv-category">\' +\n          \'<option value="gym"\' + (preview.category === "gym" ? " selected" : "") + \'>Gym Training</option>\' +\n          \'<option value="bodyweight"\' + (preview.category === "bodyweight" ? " selected" : "") + \'>Bodyweight</option>\' +\n          \'<option value="cardio"\' + (preview.category === "cardio" ? " selected" : "") + \'>Cardio</option>\' +\n        \'</select></div>\' +\n      \'</div>\' +\n      \'<div class="form-grid">\' +\n        \'<div><label>Date &amp; Time</label><input id="pv-date" type="datetime-local" value="\' + escapeHtml(preview.workout_date || "") + \'"></div>\' +\n        \'<div><label>Duration (minutes)</label><input id="pv-duration" type="number" min="0" max="1440" value="\' + (preview.duration_minutes || 0) + \'"></div>\' +\n      \'</div>\' +\n      \'<div id="pv-exercises-list">\' + exHtml + \'</div>\' +\n      \'<div class="volume-banner">\' +\n        \'<span>Total Sets: <strong id="pv-live-sets">0</strong></span>\' +\n        \'<span>Estimated Volume: <strong id="pv-live-vol">0 kg</strong></span>\' +\n      \'</div>\' +\n      \'<div class="row-between" style="margin-top:10px">\' +\n        \'<button type="button" id="pv-confirm-btn" class="button primary">Confirm &amp; Save Workout <span>↗</span></button>\' +\n        \'<button type="button" id="pv-dismiss-btn" class="button sm secondary">Dismiss</button>\' +\n      \'</div>\';\n\n    function recalcPreviewTotals() {\n      let sets = 0;\n      let vol = 0;\n      previewDrawer.querySelectorAll(".preview-set-grid").forEach((row) => {\n        sets += 1;\n        const r = parseInt(row.querySelector(".pv-reps").value || "0", 10) || 0;\n        const w = parseFloat(row.querySelector(".pv-weight").value || "0") || 0;\n        vol += r * w;\n      });\n      const sEl = previewDrawer.querySelector("#pv-live-sets");\n      const vEl = previewDrawer.querySelector("#pv-live-vol");\n      if (sEl) sEl.textContent = String(sets);\n      if (vEl) vEl.textContent = Math.round(vol).toLocaleString() + " kg";\n    }\n\n    previewDrawer.addEventListener("input", recalcPreviewTotals);\n    recalcPreviewTotals();\n\n    previewDrawer.querySelectorAll(".pv-add-set").forEach((btn) => {\n      btn.addEventListener("click", () => {\n        const card = btn.closest(".preview-ex-item");\n        const wrap = card.querySelector(".pv-sets-wrap");\n        const count = wrap.querySelectorAll(".preview-set-grid").length + 1;\n        const last = wrap.querySelector(".preview-set-grid:last-child");\n        const r = last ? last.querySelector(".pv-reps").value : 10;\n        const w = last ? last.querySelector(".pv-weight").value : 0;\n        const d = last ? last.querySelector(".pv-dist").value : 0;\n        const t = last ? last.querySelector(".pv-dur").value : 0;\n        const row = document.createElement("div");\n        row.className = "preview-set-grid";\n        row.innerHTML =\n          \'<span class="chip">#\' + count + \'</span>\' +\n          \'<input type="number" min="0" max="5000" step="1" class="pv-reps" value="\' + r + \'">\' +\n          \'<input type="number" min="0" max="2000" step="0.5" class="pv-weight" value="\' + w + \'">\' +\n          \'<input type="number" min="0" max="500" step="0.05" class="pv-dist" value="\' + d + \'">\' +\n          \'<input type="number" min="0" max="86400" step="5" class="pv-dur" value="\' + t + \'">\' +\n          \'<button type="button" class="icon-btn pv-rm-set" style="margin:0;height:36px;width:32px">×</button>\';\n        row.querySelector(".pv-rm-set").addEventListener("click", () => {\n          if (wrap.querySelectorAll(".preview-set-grid").length > 1) {\n            row.remove();\n            recalcPreviewTotals();\n          }\n        });\n        wrap.appendChild(row);\n        recalcPreviewTotals();\n      });\n    });\n\n    previewDrawer.querySelectorAll(".pv-rm-set").forEach((btn) => {\n      btn.addEventListener("click", () => {\n        const wrap = btn.closest(".pv-sets-wrap");\n        if (wrap.querySelectorAll(".preview-set-grid").length > 1) {\n          btn.closest(".preview-set-grid").remove();\n          recalcPreviewTotals();\n        }\n      });\n    });\n\n    previewDrawer.querySelectorAll(".pv-rm-ex").forEach((btn) => {\n      btn.addEventListener("click", () => {\n        const list = previewDrawer.querySelectorAll(".preview-ex-item");\n        if (list.length > 1) {\n          btn.closest(".preview-ex-item").remove();\n          recalcPreviewTotals();\n        }\n      });\n    });\n\n    previewDrawer.querySelector("#pv-dismiss-btn").addEventListener("click", () => {\n      renderWorkoutPreview(null);\n    });\n\n    previewDrawer.querySelector("#pv-confirm-btn").addEventListener("click", async () => {\n      const confirmBtn = previewDrawer.querySelector("#pv-confirm-btn");\n      const exercises = [];\n      previewDrawer.querySelectorAll(".preview-ex-item").forEach((card) => {\n        const name = card.querySelector(".pv-ex-name").value.trim();\n        const category = card.querySelector(".pv-ex-cat").value;\n        const rest_seconds = parseInt(card.querySelector(".pv-ex-rest").value || "60", 10) || 0;\n        const sets = [];\n        card.querySelectorAll(".preview-set-grid").forEach((row) => {\n          sets.push({\n            reps: Math.max(0, parseInt(row.querySelector(".pv-reps").value || "0", 10) || 0),\n            weight_kg: Math.max(0, parseFloat(row.querySelector(".pv-weight").value || "0") || 0),\n            distance_km: Math.max(0, parseFloat(row.querySelector(".pv-dist").value || "0") || 0),\n            duration_seconds: Math.max(0, parseInt(row.querySelector(".pv-dur").value || "0", 10) || 0),\n          });\n        });\n        if (name && sets.length) {\n          exercises.push({ name, category, rest_seconds, notes: "", sets });\n        }\n      });\n\n      if (!exercises.length) {\n        setStatus("Add at least one exercise before saving.");\n        return;\n      }\n\n      confirmBtn.disabled = true;\n      confirmBtn.textContent = "Saving to Database...";\n\n      try {\n        const resp = await fetch("/api/workouts/confirm", {\n          method: "POST",\n          headers: {\n            "Content-Type": "application/json",\n            "X-CSRFToken": csrfToken,\n          },\n          body: JSON.stringify({\n            title: previewDrawer.querySelector("#pv-title").value.trim() || "Workout",\n            category: previewDrawer.querySelector("#pv-category").value,\n            workout_date: previewDrawer.querySelector("#pv-date").value,\n            duration_minutes: parseInt(previewDrawer.querySelector("#pv-duration").value || "0", 10) || 0,\n            notes: activePreview.notes || "Logged via AI Senpai",\n            submission_token: activePreview.submission_token,\n            exercises: exercises,\n          }),\n        });\n        const data = await resp.json();\n        if (!resp.ok) {\n          setStatus(data.error || "Could not save workout.");\n          confirmBtn.disabled = false;\n          confirmBtn.textContent = "Confirm & Save Workout ↗";\n          return;\n        }\n        renderWorkoutPreview(null);\n        appendMessage("ai", data.message || "Workout saved!", false);\n        setStatus("Saved! Refreshing your RPG stats...");\n        setTimeout(() => { window.location.reload(); }, 900);\n      } catch (err) {\n        setStatus("Network error while saving workout. Please try again.");\n        confirmBtn.disabled = false;\n        confirmBtn.textContent = "Confirm & Save Workout ↗";\n      }\n    });\n\n    previewDrawer.scrollIntoView({ behavior: "smooth", block: "nearest" });\n  }\n\n  // ---------------------------------------------------------------------------\n  // 3. AI Senpai Chat & Natural-Language Workout Extraction\n  // ---------------------------------------------------------------------------\n  if (form) {\n    form.addEventListener("submit", async (e) => {\n      e.preventDefault();\n      const prompt = (input.value || "").trim();\n      if (!prompt) return;\n\n      appendMessage("user", prompt, false);\n      input.value = "";\n      input.style.height = "auto";\n      submitBtn.disabled = true;\n      setStatus("");\n      const thinkingBubble = appendMessage("ai", "__TYPING__", false);\n\n      try {\n        const resp = await fetch("/api/senpai", {\n          method: "POST",\n          headers: {\n            "Content-Type": "application/json",\n            "X-CSRFToken": csrfToken,\n          },\n          body: JSON.stringify({ prompt: prompt, include_history: true }),\n        });\n        const data = await resp.json();\n        if (!resp.ok) {\n          thinkingBubble.classList.add("error");\n          thinkingBubble.innerHTML = formatAssistantText(\n            data.error || "AI Senpai could not process your request right now."\n          );\n        } else {\n          thinkingBubble.innerHTML = formatAssistantText(data.reply || "Done.");\n          if (data.workout_preview) {\n            renderWorkoutPreview(data.workout_preview);\n          }\n        }\n      } catch (err) {\n        thinkingBubble.classList.add("error");\n        thinkingBubble.innerHTML = formatAssistantText(\n          "Network error while contacting AI Senpai. Please check your connection and try again."\n        );\n      } finally {\n        submitBtn.disabled = false;\n        scrollChatToBottom();\n      }\n    });\n  }\n\n  // ---------------------------------------------------------------------------\n  // 4. Optional Camera-Based Fitness Assistant (Client-Side MediaPipe Pose)\n  // ---------------------------------------------------------------------------\n  const camDrawer = document.getElementById("camera-assistant-drawer");\n  const camStartBtn = document.getElementById("cam-start-btn");\n  const camStopBtn = document.getElementById("cam-stop-btn");\n  const camLogBtn = document.getElementById("cam-send-preview-btn");\n  const camExSelect = document.getElementById("cam-exercise-select");\n  const camVideo = document.getElementById("cam-video");\n  const camCanvas = document.getElementById("cam-canvas");\n  const camRepsEl = document.getElementById("cam-reps-val");\n  const camConfEl = document.getElementById("cam-conf-val");\n  const camCueEl = document.getElementById("cam-cue-val");\n\n  let mediaStream = null;\n  let rafId = null;\n  let poseLandmarker = null;\n  let camReps = 0;\n  let camStage = "up";\n\n  function stopCameraImmediately() {\n    if (rafId) {\n      cancelAnimationFrame(rafId);\n      rafId = null;\n    }\n    if (mediaStream) {\n      mediaStream.getTracks().forEach((t) => t.stop());\n      mediaStream = null;\n    }\n    if (camVideo) {\n      camVideo.srcObject = null;\n    }\n    if (camCanvas) {\n      const ctx = camCanvas.getContext("2d");\n      if (ctx) ctx.clearRect(0, 0, camCanvas.width, camCanvas.height);\n    }\n    if (camStartBtn) camStartBtn.disabled = false;\n    if (camStopBtn) camStopBtn.disabled = true;\n    if (camCueEl) camCueEl.textContent = "Camera stopped. Video is never stored or uploaded.";\n  }\n\n  window.addEventListener("beforeunload", stopCameraImmediately);\n  document.addEventListener("visibilitychange", () => {\n    if (document.hidden && mediaStream) stopCameraImmediately();\n  });\n\n  if (camToggleBtn && camDrawer) {\n    camToggleBtn.addEventListener("click", () => {\n      if (camDrawer.hidden) {\n        camDrawer.hidden = false;\n        camDrawer.scrollIntoView({ behavior: "smooth", block: "nearest" });\n      } else {\n        stopCameraImmediately();\n        camDrawer.hidden = true;\n      }\n    });\n  }\n\n  function calcAngle(a, b, c) {\n    const rad = Math.atan2(c.y - b.y, c.x - b.x) - Math.atan2(a.y - b.y, a.x - b.x);\n    let deg = Math.abs((rad * 180) / Math.PI);\n    if (deg > 180) deg = 360 - deg;\n    return deg;\n  }\n\n  async function loadPoseLandmarker() {\n    if (poseLandmarker) return poseLandmarker;\n    const visionMod = await import("https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/vision_bundle.mjs");\n    const fileset = await visionMod.FilesetResolver.forVisionTasks(\n      "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm"\n    );\n    poseLandmarker = await visionMod.PoseLandmarker.createFromOptions(fileset, {\n      baseOptions: {\n        modelAssetPath:\n          "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",\n      },\n      runningMode: "VIDEO",\n      numPoses: 1,\n    });\n    return poseLandmarker;\n  }\n\n  if (camStartBtn) {\n    camStartBtn.addEventListener("click", async () => {\n      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {\n        if (camCueEl) camCueEl.textContent = "Camera API is unavailable in this browser. Use text or voice logging instead.";\n        return;\n      }\n      camStartBtn.disabled = true;\n      camReps = 0;\n      camStage = "up";\n      if (camRepsEl) camRepsEl.textContent = "0";\n      if (camConfEl) camConfEl.textContent = "--";\n      if (camLogBtn) camLogBtn.disabled = true;\n      if (camCueEl) camCueEl.textContent = "Requesting camera permission...";\n\n      try {\n        mediaStream = await navigator.mediaDevices.getUserMedia({\n          video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } },\n          audio: false,\n        });\n        camVideo.srcObject = mediaStream;\n        await camVideo.play();\n        if (camStopBtn) camStopBtn.disabled = false;\n        if (camCueEl) camCueEl.textContent = "Loading on-device pose model...";\n\n        let landmarker = null;\n        try {\n          landmarker = await loadPoseLandmarker();\n        } catch (modelErr) {\n          if (camCueEl) {\n            camCueEl.textContent =\n              "On-device pose model could not load (offline or blocked CDN). Rep counting is paused—no reps will be invented.";\n          }\n          return;\n        }\n\n        if (camCueEl) camCueEl.textContent = "Pose tracking active locally. Keep full joints visible.";\n        const ctx = camCanvas.getContext("2d");\n\n        const loop = () => {\n          if (!mediaStream || !camVideo || camVideo.readyState < 2) return;\n          camCanvas.width = camVideo.videoWidth || 640;\n          camCanvas.height = camVideo.videoHeight || 480;\n          ctx.clearRect(0, 0, camCanvas.width, camCanvas.height);\n\n          const res = landmarker.detectForVideo(camVideo, performance.now());\n          const lm = res && res.landmarks && res.landmarks[0];\n          if (!lm) {\n            if (camConfEl) camConfEl.textContent = "0%";\n            if (camCueEl) camCueEl.textContent = "No body detected. Step back so your joints are clearly visible.";\n          } else {\n            const ex = camExSelect ? camExSelect.value : "squat";\n            let a, b, c, downThresh, upThresh, cueDown, cueUp;\n            if (ex === "squat") {\n              a = lm[24]; b = lm[26]; c = lm[28];\n              downThresh = 100; upThresh = 160;\n              cueDown = "Good squat depth — drive up smoothly.";\n              cueUp = "Stand tall, brace core, lower hips toward parallel.";\n            } else if (ex === "pushup") {\n              a = lm[12]; b = lm[14]; c = lm[16];\n              downThresh = 95; upThresh = 160;\n              cueDown = "Solid bottom position — press back up.";\n              cueUp = "Keep body in a straight line and lower chest under control.";\n            } else {\n              a = lm[12]; b = lm[14]; c = lm[16];\n              downThresh = 55; upThresh = 150;\n              cueDown = "Full curl squeeze — lower slowly.";\n              cueUp = "Keep elbows tucked and curl smoothly.";\n            }\n\n            const conf = Math.round((((a.visibility || 0) + (b.visibility || 0) + (c.visibility || 0)) / 3) * 100);\n            if (camConfEl) camConfEl.textContent = conf + "%";\n\n            ctx.fillStyle = conf >= 65 ? "#34d399" : "#fbbf24";\n            [a, b, c].forEach((pt) => {\n              ctx.beginPath();\n              ctx.arc(pt.x * camCanvas.width, pt.y * camCanvas.height, 6, 0, Math.PI * 2);\n              ctx.fill();\n            });\n\n            if (conf < 65) {\n              if (camCueEl) camCueEl.textContent = "Low pose confidence (" + conf + "%). Adjust lighting or framing—reps paused.";\n            } else {\n              const angle = calcAngle(a, b, c);\n              if (angle <= downThresh) {\n                camStage = "down";\n                if (camCueEl) camCueEl.textContent = cueDown;\n              } else if (angle >= upThresh && camStage === "down") {\n                camStage = "up";\n                camReps += 1;\n                if (camRepsEl) camRepsEl.textContent = String(camReps);\n                if (camLogBtn) camLogBtn.disabled = false;\n                if (camCueEl) camCueEl.textContent = "Rep #" + camReps + " counted! " + cueUp;\n              } else if (camStage === "up") {\n                if (camCueEl) camCueEl.textContent = cueUp;\n              }\n            }\n          }\n          rafId = requestAnimationFrame(loop);\n        };\n        rafId = requestAnimationFrame(loop);\n      } catch (permErr) {\n        stopCameraImmediately();\n        if (camCueEl) {\n          camCueEl.textContent =\n            "Camera access was denied or no camera was found. You can log workouts via text or voice instead.";\n        }\n      }\n    });\n  }\n\n  if (camStopBtn) {\n    camStopBtn.addEventListener("click", stopCameraImmediately);\n  }\n\n  if (camLogBtn) {\n    camLogBtn.addEventListener("click", () => {\n      if (camReps <= 0) return;\n      const exKey = camExSelect ? camExSelect.value : "squat";\n      const labelMap = { squat: "Bodyweight Squats", pushup: "Push-ups", curl: "Bicep Curls" };\n      const catMap = { squat: "bodyweight", pushup: "bodyweight", curl: "gym" };\n      const nowIso = new Date().toISOString().slice(0, 16);\n      const token = "cam-" + Date.now() + "-" + Math.random().toString(16).slice(2, 10);\n      stopCameraImmediately();\n      renderWorkoutPreview({\n        title: labelMap[exKey] + " (Camera Session)",\n        category: catMap[exKey],\n        workout_date: nowIso,\n        duration_minutes: 5,\n        notes: "Detected via on-device Camera Assistant. Review before saving.",\n        submission_token: token,\n        estimated_xp: 55,\n        missing_fields: exKey === "curl" ? ["Weight (kg) was not detected by camera — enter if weighted."] : [],\n        exercises: [\n          {\n            name: labelMap[exKey],\n            category: catMap[exKey],\n            rest_seconds: 60,\n            sets: [{ reps: camReps, weight_kg: 0, distance_km: 0, duration_seconds: 0 }],\n          },\n        ],\n      });\n      setStatus("Camera reps loaded into Workout Preview. Confirm to save.");\n    });\n  }\n}\n\nfunction initWorkoutBuilder(builder) {\n  const container = document.getElementById("exercises-container");\n  const addExBtn = document.getElementById("add-exercise-btn");\n  const categorySelect = document.getElementById("workout-category");\n  const payloadInput = document.getElementById("exercises-json");\n  const liveVolumeEl = document.getElementById("live-volume-value");\n  const liveSetsEl = document.getElementById("live-sets-value");\n  const form = builder.closest("form");\n\n  let initialData = [];\n  try {\n    const raw = builder.getAttribute("data-initial") || "[]";\n    initialData = JSON.parse(raw);\n  } catch (e) {\n    initialData = [];\n  }\n\n  function createSetRow(setData, exCat) {\n    const row = document.createElement("div");\n    row.className = "set-row";\n    const reps = setData && setData.reps != null ? setData.reps : (exCat === "cardio" ? 0 : 10);\n    const weight = setData && setData.weight_kg != null ? setData.weight_kg : (exCat === "gym" ? 20 : 0);\n    const dist = setData && setData.distance_km != null ? setData.distance_km : (exCat === "cardio" ? 1 : 0);\n    const dur = setData && setData.duration_seconds != null ? setData.duration_seconds : (exCat === "cardio" ? 300 : 0);\n\n    row.innerHTML =\n      \'<div class="set-num">S</div>\' +\n      \'<div><label>Reps</label><input type="number" min="0" max="5000" step="1" class="s-reps" value="\' + reps + \'"></div>\' +\n      \'<div><label>Weight (kg)</label><input type="number" min="0" max="2000" step="0.5" class="s-weight" value="\' + weight + \'"></div>\' +\n      \'<div><label>Dist (km)</label><input type="number" min="0" max="500" step="0.05" class="s-dist" value="\' + dist + \'"></div>\' +\n      \'<div><label>Dur (sec)</label><input type="number" min="0" max="86400" step="5" class="s-dur" value="\' + dur + \'"></div>\' +\n      \'<button type="button" class="icon-btn remove-set-btn" title="Remove set">×</button>\';\n\n    row.querySelector(".remove-set-btn").addEventListener("click", () => {\n      const parent = row.parentElement;\n      if (parent.querySelectorAll(".set-row").length > 1) {\n        row.remove();\n        renumberSets(parent);\n        recalcSummary();\n      }\n    });\n    row.querySelectorAll("input").forEach((inp) => inp.addEventListener("input", recalcSummary));\n    return row;\n  }\n\n  function renumberSets(setsContainer) {\n    setsContainer.querySelectorAll(".set-row").forEach((r, idx) => {\n      const badge = r.querySelector(".set-num");\n      if (badge) badge.textContent = "#" + (idx + 1);\n    });\n  }\n\n  function createExerciseBlock(exData) {\n    const block = document.createElement("div");\n    block.className = "exercise-block";\n    const defaultCat = (exData && exData.category) || (categorySelect ? categorySelect.value : "gym");\n    const nameVal = (exData && exData.name) || "";\n    const restVal = exData && exData.rest_seconds != null ? exData.rest_seconds : 60;\n    const notesVal = (exData && exData.notes) || "";\n\n    block.innerHTML =\n      \'<div class="exercise-head">\' +\n        \'<span class="eyebrow">EXERCISE</span>\' +\n        \'<button type="button" class="button sm danger remove-ex-btn">Remove</button>\' +\n      \'</div>\' +\n      \'<div class="form-grid-3">\' +\n        \'<div><label>Exercise Name *</label><input type="text" class="ex-name" maxlength="80" placeholder="e.g. Bench Press, Push-ups, Running" required></div>\' +\n        \'<div><label>Category</label><select class="ex-cat">\' +\n          \'<option value="gym">Gym Training</option>\' +\n          \'<option value="bodyweight">Bodyweight</option>\' +\n          \'<option value="cardio">Cardio</option>\' +\n        \'</select></div>\' +\n        \'<div><label>Rest (sec)</label><input type="number" class="ex-rest" min="0" max="1800" step="5"></div>\' +\n      \'</div>\' +\n      \'<div><label>Exercise Notes (optional)</label><input type="text" class="ex-notes" maxlength="200" placeholder="Form cues, tempo, machine setting..."></div>\' +\n      \'<div class="sets-container"></div>\' +\n      \'<button type="button" class="button sm secondary add-set-btn">+ Add Set</button>\';\n\n    block.querySelector(".ex-name").value = nameVal;\n    block.querySelector(".ex-cat").value = defaultCat;\n    block.querySelector(".ex-rest").value = restVal;\n    block.querySelector(".ex-notes").value = notesVal;\n\n    const setsContainer = block.querySelector(".sets-container");\n    const sets = (exData && Array.isArray(exData.sets) && exData.sets.length) ? exData.sets : [{}];\n    sets.forEach((s) => setsContainer.appendChild(createSetRow(s, defaultCat)));\n    renumberSets(setsContainer);\n\n    block.querySelector(".add-set-btn").addEventListener("click", () => {\n      const lastRow = setsContainer.querySelector(".set-row:last-child");\n      let cloneData = {};\n      if (lastRow) {\n        cloneData = {\n          reps: lastRow.querySelector(".s-reps").value,\n          weight_kg: lastRow.querySelector(".s-weight").value,\n          distance_km: lastRow.querySelector(".s-dist").value,\n          duration_seconds: lastRow.querySelector(".s-dur").value,\n        };\n      }\n      setsContainer.appendChild(createSetRow(cloneData, block.querySelector(".ex-cat").value));\n      renumberSets(setsContainer);\n      recalcSummary();\n    });\n\n    block.querySelector(".remove-ex-btn").addEventListener("click", () => {\n      if (container.querySelectorAll(".exercise-block").length > 1) {\n        block.remove();\n        recalcSummary();\n      } else {\n        window.alert("A workout must contain at least one exercise.");\n      }\n    });\n\n    return block;\n  }\n\n  function serializeExercises() {\n    const list = [];\n    container.querySelectorAll(".exercise-block").forEach((block) => {\n      const name = block.querySelector(".ex-name").value.trim();\n      const category = block.querySelector(".ex-cat").value;\n      const restSeconds = parseInt(block.querySelector(".ex-rest").value || "60", 10) || 0;\n      const notes = block.querySelector(".ex-notes").value.trim();\n      const sets = [];\n      block.querySelectorAll(".set-row").forEach((row) => {\n        sets.push({\n          reps: Math.max(0, parseInt(row.querySelector(".s-reps").value || "0", 10) || 0),\n          weight_kg: Math.max(0, parseFloat(row.querySelector(".s-weight").value || "0") || 0),\n          distance_km: Math.max(0, parseFloat(row.querySelector(".s-dist").value || "0") || 0),\n          duration_seconds: Math.max(0, parseInt(row.querySelector(".s-dur").value || "0", 10) || 0),\n          rest_seconds: restSeconds,\n        });\n      });\n      list.push({ name, category, rest_seconds: restSeconds, notes, sets });\n    });\n    return list;\n  }\n\n  function recalcSummary() {\n    const data = serializeExercises();\n    let totalVol = 0;\n    let totalSets = 0;\n    data.forEach((ex) => {\n      ex.sets.forEach((s) => {\n        totalSets += 1;\n        totalVol += (s.reps || 0) * (s.weight_kg || 0);\n      });\n    });\n    if (liveVolumeEl) liveVolumeEl.textContent = Math.round(totalVol).toLocaleString() + " kg";\n    if (liveSetsEl) liveSetsEl.textContent = String(totalSets);\n    if (payloadInput) payloadInput.value = JSON.stringify(data);\n  }\n\n  if (initialData.length > 0) {\n    initialData.forEach((ex) => container.appendChild(createExerciseBlock(ex)));\n  } else {\n    container.appendChild(createExerciseBlock(null));\n  }\n  recalcSummary();\n\n  if (addExBtn) {\n    addExBtn.addEventListener("click", () => {\n      container.appendChild(createExerciseBlock(null));\n      recalcSummary();\n    });\n  }\n\n  if (form) {\n    form.addEventListener("submit", (e) => {\n      const data = serializeExercises();\n      const missingName = data.some((ex) => !ex.name);\n      if (missingName) {\n        e.preventDefault();\n        window.alert("Please enter a name for every exercise.");\n        const btn = form.querySelector(\'button[type="submit"]\');\n        if (btn) {\n          btn.disabled = false;\n          if (btn.dataset.originalText) btn.textContent = btn.dataset.originalText;\n        }\n        return;\n      }\n      if (payloadInput) payloadInput.value = JSON.stringify(data);\n    });\n  }\n}\n\nfunction initExerciseProgressChart(selectEl) {\n  const dataEl = document.getElementById("exercise-progress-data");\n  const chartBox = document.getElementById("exercise-progress-chart");\n  if (!dataEl || !chartBox) return;\n\n  let map = {};\n  try {\n    map = JSON.parse(dataEl.textContent || "{}");\n  } catch (e) {\n    map = {};\n  }\n\n  function render(name) {\n    const points = map[name] || [];\n    if (!points.length) {\n      chartBox.innerHTML = \'<p style="color:#92929f;font-size:12px">No logged sessions for this exercise yet.</p>\';\n      return;\n    }\n    const maxVal = Math.max(...points.map((p) => p.metric_value || 0), 1);\n    const cols = points.map((p) => {\n      const pct = Math.max(6, Math.round(((p.metric_value || 0) / maxVal) * 100));\n      return (\n        \'<div class="bar-col">\' +\n          \'<div class="bar-val">\' + escapeHtml(p.label_value) + \'</div>\' +\n          \'<div class="bar-fill" style="height:\' + pct + \'%"></div>\' +\n          \'<div class="bar-lbl">\' + escapeHtml(p.date) + \'</div>\' +\n        \'</div>\'\n      );\n    }).join("");\n    chartBox.innerHTML = \'<div class="bar-chart">\' + cols + \'</div>\';\n  }\n\n  selectEl.addEventListener("change", () => render(selectEl.value));\n  if (selectEl.value) render(selectEl.value);\n}\n', 'manifest.json': '{\n  "id": "/",\n  "name": "RepQuest",\n  "short_name": "RepQuest",\n  "description": "AI-first fitness RPG. Talk to AI Senpai, log workouts automatically, earn XP and level up.",\n  "start_url": "/dashboard",\n  "scope": "/",\n  "display": "standalone",\n  "orientation": "portrait",\n  "background_color": "#050508",\n  "theme_color": "#050508",\n  "icons": [\n    {\n      "src": "/static/icons/icon-192.svg",\n      "sizes": "192x192",\n      "type": "image/svg+xml",\n      "purpose": "any maskable"\n    },\n    {\n      "src": "/static/icons/icon-512.svg",\n      "sizes": "512x512",\n      "type": "image/svg+xml",\n      "purpose": "any maskable"\n    }\n  ]\n}\n', 'icons/icon-192.svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">\n<rect width="192" height="192" rx="38" fill="#050508"/>\n<path d="M40 40h112v90l-56 28-56-28z" fill="#ff2e4c"/>\n<path d="M64 116V67h15l17 25 17-25h15v49h-17V94l-15 22-15-22v22z" fill="#fff"/>\n</svg>\n', 'icons/icon-512.svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">\n<rect width="512" height="512" rx="100" fill="#050508"/>\n<path d="M105 105h302v245L256 425 105 350z" fill="#ff2e4c"/>\n<path d="M168 309V178h41l47 67 47-67h41v131h-46v-60l-42 60-42-60v60z" fill="#fff"/>\n</svg>\n'}
SERVICE_WORKER = 'const CACHE_NAME = "repquest-shell-v5";\nconst APP_SHELL = [\n  "/static/css/style.css",\n  "/static/js/app.js",\n  "/static/manifest.json",\n  "/static/icons/icon-192.svg",\n  "/static/icons/icon-512.svg"\n];\n\nself.addEventListener("install", (event) => {\n  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)));\n  self.skipWaiting();\n});\n\nself.addEventListener("activate", (event) => {\n  event.waitUntil(\n    caches.keys().then((keys) =>\n      Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key)))\n    )\n  );\n  self.clients.claim();\n});\n\n// Cache ONLY static app-shell assets. Never cache authenticated HTML, POST, or API responses.\nself.addEventListener("fetch", (event) => {\n  const request = event.request;\n  const url = new URL(request.url);\n  if (request.method !== "GET" || url.origin !== self.location.origin) return;\n\n  if (url.pathname.startsWith("/static/")) {\n    event.respondWith(\n      caches.match(request).then((cached) =>\n        cached || fetch(request).then((response) => {\n          if (response.ok) {\n            const copy = response.clone();\n            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));\n          }\n          return response;\n        })\n      )\n    );\n    return;\n  }\n\n  if (request.mode === "navigate") {\n    event.respondWith(\n      fetch(request).catch(() =>\n        new Response(\n          \'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Offline — RepQuest</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#050508;color:#f5f5f8;font-family:system-ui,sans-serif;padding:24px;text-align:center}.box{max-width:360px;padding:28px;border-radius:14px;background:#111118;border:1px solid rgba(255,255,255,.1)}h1{color:#ff2e4c;margin:0 0 10px}p{color:#b4b4c4;font-size:13px;line-height:1.5}</style></head><body><div class="box"><h1>OFFLINE</h1><p>RepQuest requires a connection to sync your workouts and RPG progression. Reconnect and refresh.</p></div></body></html>\',\n          { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } }\n        )\n      )\n    );\n  }\n});\n'

REQUIRED_TEMPLATES = (
    "base.html",
    "landing.html",
    "auth.html",
    "dashboard.html",
    "workouts.html",
    "workout_form.html",
    "workout_detail.html",
    "exercise_history.html",
    "achievements.html",
    "challenges.html",
    "stats.html",
    "senpai.html",
    "privacy.html",
    "error.html",
)
for _tpl in REQUIRED_TEMPLATES:
    if _tpl not in TEMPLATES:
        raise RuntimeError(f"Missing required embedded template: {_tpl}")

app = Flask(__name__, static_folder=None, template_folder=None)
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(name)s: %(message)s")
app.logger.setLevel(logging.INFO)
_template_loader = DictLoader(TEMPLATES)
app.jinja_loader = _template_loader
app.jinja_env.loader = _template_loader
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-this-before-deploying"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    WTF_CSRF_TIME_LIMIT=3600,
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "info"


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class User(UserMixin):
    def __init__(self, user_id, username, email, created_at):
        self.id = str(user_id)
        self.username = username
        self.email = email
        self.created_at = created_at


@login_manager.user_loader
def load_user(user_id):
    row = get_db().execute(
        "SELECT id, username, email, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return User(row["id"], row["username"], row["email"], row["created_at"])


def get_user_preferences(db, user_id: int) -> dict:
    row = db.execute(
        "SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row:
        return dict(row)
    return {
        "user_id": user_id,
        "fitness_goal": "general_fitness",
        "experience_level": "beginner",
        "preferred_unit": "kg",
        "weekly_target_days": 4,
        "notes": "",
    }


# ==============================================================================
# RPG PROGRESSION, PR, ACHIEVEMENT, CHALLENGE & ANALYTICS ENGINE
# ==============================================================================
def normalize_exercise_name(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def calculate_level_info(total_xp: int) -> dict:
    xp = max(0, int(total_xp or 0))
    level = 1
    remaining = xp
    while True:
        needed = 500 + (level - 1) * 150
        if remaining >= needed:
            remaining -= needed
            level += 1
        else:
            break
    xp_for_next = 500 + (level - 1) * 150
    rank = "INITIATE"
    for min_lvl, rank_name in RANKS:
        if level >= min_lvl:
            rank = rank_name
            break
    pct = min(100, int(round((remaining / xp_for_next) * 100))) if xp_for_next else 0
    return {
        "total_xp": xp,
        "level": level,
        "rank": rank,
        "xp_in_level": remaining,
        "xp_for_next": xp_for_next,
        "xp_percent": pct,
    }


def calculate_workout_xp(
    category: str,
    duration_minutes: int,
    total_sets: int,
    total_reps: int,
    total_volume: float,
    total_distance_km: float,
) -> int:
    """Transparent, consistent server-side XP calculation (capped at 300 XP/workout)."""
    xp = 50
    xp += min(int(total_sets) * 5, 100)
    if category == "gym":
        xp += min(int(total_volume // 250) * 5, 100)
    elif category == "cardio":
        xp += min(int(total_distance_km * 12) + int(duration_minutes // 5) * 3, 100)
    else:
        xp += min(int(total_reps // 15) * 5 + int(total_volume // 500) * 5, 100)
    return min(max(xp, 50), 300)


def award_xp(
    db,
    user_id: int,
    source_type: str,
    source_key: str,
    xp_amount: int,
    description: str,
    update_if_exists: bool = False,
) -> bool:
    """Idempotent server-side XP grant. Prevents duplicate XP on refresh/resubmit."""
    if xp_amount <= 0:
        return False
    existing = db.execute(
        "SELECT id FROM xp_transactions WHERE user_id = ? AND source_type = ? AND source_key = ?",
        (user_id, source_type, source_key),
    ).fetchone()
    if existing:
        if update_if_exists:
            db.execute(
                "UPDATE xp_transactions SET xp_amount = ?, description = ? WHERE id = ?",
                (int(xp_amount), description, existing["id"]),
            )
            return True
        return False
    db.execute(
        """
        INSERT INTO xp_transactions (user_id, source_type, source_key, xp_amount, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, source_type, source_key, int(xp_amount), description, utc_now_str()),
    )
    return True


def _parse_date_only(value: str):
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def compute_streaks(date_strings: list[str], today: date | None = None) -> dict:
    today = today or datetime.now(timezone.utc).date()
    unique_days = sorted({d for s in date_strings if (d := _parse_date_only(s)) is not None})
    if not unique_days:
        return {"current_streak": 0, "best_streak": 0, "weekly_active_days": 0}

    best = 1
    run = 1
    for i in range(1, len(unique_days)):
        if (unique_days[i] - unique_days[i - 1]).days == 1:
            run += 1
            best = max(best, run)
        else:
            run = 1

    day_set = set(unique_days)
    current = 0
    cursor = today if today in day_set else (today - timedelta(days=1))
    while cursor in day_set:
        current += 1
        cursor -= timedelta(days=1)

    week_cutoff = today - timedelta(days=6)
    weekly_active = sum(1 for d in unique_days if week_cutoff <= d <= today)
    return {
        "current_streak": current,
        "best_streak": best,
        "weekly_active_days": weekly_active,
    }


def recalculate_personal_records(
    db, user_id: int, normalized_names: set[str] | None = None, trigger_workout_id: int | None = None
) -> int:
    if normalized_names is None:
        rows = db.execute(
            "SELECT DISTINCT normalized_name FROM exercises WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        normalized_names = {r["normalized_name"] for r in rows}
        existing_prs = db.execute(
            "SELECT DISTINCT normalized_name FROM personal_records WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        normalized_names |= {r["normalized_name"] for r in existing_prs}

    new_pr_count = 0
    for norm in normalized_names:
        prev_map = {
            r["record_type"]: r["record_value"]
            for r in db.execute(
                "SELECT record_type, record_value FROM personal_records WHERE user_id = ? AND normalized_name = ?",
                (user_id, norm),
            ).fetchall()
        }
        rows = db.execute(
            """
            SELECT e.name, e.category, w.id AS workout_id, w.workout_date,
                   s.reps, s.weight_kg, s.distance_km, s.volume
            FROM workout_sets s
            JOIN exercises e ON e.id = s.exercise_id
            JOIN workouts w ON w.id = s.workout_id
            WHERE s.user_id = ? AND e.normalized_name = ?
            ORDER BY w.workout_date ASC, s.id ASC
            """,
            (user_id, norm),
        ).fetchall()

        db.execute(
            "DELETE FROM personal_records WHERE user_id = ? AND normalized_name = ?",
            (user_id, norm),
        )
        if not rows:
            continue

        candidates = {}
        display_name = rows[-1]["name"]
        category = rows[-1]["category"]

        def _consider(rtype, val, unit, wid, wdate):
            if val <= 0:
                return
            cur = candidates.get(rtype)
            if cur is None or val > cur[0]:
                candidates[rtype] = (val, unit, wid, wdate)

        for r in rows:
            _consider("max_weight", float(r["weight_kg"]), "kg", r["workout_id"], r["workout_date"])
            _consider("max_reps", float(r["reps"]), "reps", r["workout_id"], r["workout_date"])
            _consider("max_distance", float(r["distance_km"]), "km", r["workout_id"], r["workout_date"])
            _consider("max_volume", float(r["volume"]), "kg", r["workout_id"], r["workout_date"])

        for rtype, (val, unit, wid, wdate) in candidates.items():
            db.execute(
                """
                INSERT INTO personal_records
                    (user_id, exercise_name, normalized_name, category, record_type, record_value, unit, workout_id, achieved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, display_name, norm, category, rtype, val, unit, wid, wdate),
            )
            if trigger_workout_id and wid == trigger_workout_id:
                prev_val = prev_map.get(rtype, 0)
                if val > prev_val:
                    new_pr_count += 1
                    award_xp(
                        db,
                        user_id,
                        "pr",
                        f"pr:{norm}:{rtype}:{wid}",
                        50,
                        f"Personal Record: {display_name} ({rtype.replace('_', ' ')}: {val:g} {unit})",
                    )
    return new_pr_count


def _user_metric_snapshot(db, user_id: int) -> dict:
    w = db.execute(
        """
        SELECT COUNT(*) AS total_workouts,
               COALESCE(SUM(duration_minutes), 0) AS total_duration_min,
               COALESCE(SUM(total_sets), 0) AS total_sets,
               COALESCE(SUM(total_reps), 0) AS total_reps,
               COALESCE(SUM(total_volume), 0) AS total_volume_kg,
               COALESCE(SUM(total_distance_km), 0) AS total_cardio_km
        FROM workouts WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()

    bw_reps = db.execute(
        """
        SELECT COALESCE(SUM(s.reps), 0) AS reps
        FROM workout_sets s
        JOIN exercises e ON e.id = s.exercise_id
        WHERE s.user_id = ? AND e.category = 'bodyweight'
        """,
        (user_id,),
    ).fetchone()["reps"]

    pr_count = db.execute(
        "SELECT COUNT(*) AS c FROM personal_records WHERE user_id = ?",
        (user_id,),
    ).fetchone()["c"]

    dates = [
        r["workout_date"]
        for r in db.execute(
            "SELECT workout_date FROM workouts WHERE user_id = ?", (user_id,)
        ).fetchall()
    ]
    streaks = compute_streaks(dates)

    return {
        "total_workouts": int(w["total_workouts"]),
        "total_duration_min": int(w["total_duration_min"]),
        "total_sets": int(w["total_sets"]),
        "total_reps": int(w["total_reps"]),
        "total_volume_kg": float(w["total_volume_kg"]),
        "total_cardio_km": float(w["total_cardio_km"]),
        "bodyweight_reps": int(bw_reps),
        "total_prs": int(pr_count),
        "current_streak": streaks["current_streak"],
        "best_streak": streaks["best_streak"],
        "weekly_active_days": streaks["weekly_active_days"],
    }


def evaluate_achievements(db, user_id: int) -> list[str]:
    snap = _user_metric_snapshot(db, user_id)
    achievements = db.execute("SELECT * FROM achievements ORDER BY id ASC").fetchall()
    unlocked_ids = {
        r["achievement_id"]
        for r in db.execute(
            "SELECT achievement_id FROM user_achievements WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    }
    newly_unlocked = []
    now_str = utc_now_str()
    for ach in achievements:
        if ach["id"] in unlocked_ids:
            continue
        current_val = float(snap.get(ach["metric"], 0))
        if current_val >= float(ach["target_value"]):
            db.execute(
                "INSERT INTO user_achievements (user_id, achievement_id, unlocked_at) VALUES (?, ?, ?)",
                (user_id, ach["id"], now_str),
            )
            award_xp(
                db,
                user_id,
                "achievement",
                f"achievement:{ach['code']}",
                int(ach["xp_reward"]),
                f"Achievement Unlocked: {ach['title']}",
            )
            newly_unlocked.append(ach["title"])
    return newly_unlocked


def _period_keys(now_date: date | None = None):
    d = now_date or datetime.now(timezone.utc).date()
    today_key = d.isoformat()
    iso = d.isocalendar()
    week_key = f"{iso.year}-W{iso.week:02d}"
    week_start = d - timedelta(days=d.weekday())
    week_end = week_start + timedelta(days=6)
    return today_key, week_key, week_start.isoformat(), week_end.isoformat()


def _query_metric_in_range(db, user_id: int, metric: str, start_iso: str, end_iso: str | None = None) -> float:
    if end_iso:
        row = db.execute(
            """
            SELECT COUNT(*) AS workouts,
                   COALESCE(SUM(total_volume), 0) AS volume_kg,
                   COALESCE(SUM(total_distance_km), 0) AS cardio_km,
                   COALESCE(SUM(total_reps), 0) AS reps,
                   COALESCE(SUM(duration_minutes), 0) AS duration_min
            FROM workouts
            WHERE user_id = ? AND SUBSTR(workout_date, 1, 10) >= ? AND SUBSTR(workout_date, 1, 10) <= ?
            """,
            (user_id, start_iso, end_iso),
        ).fetchone()
    else:
        row = db.execute(
            """
            SELECT COUNT(*) AS workouts,
                   COALESCE(SUM(total_volume), 0) AS volume_kg,
                   COALESCE(SUM(total_distance_km), 0) AS cardio_km,
                   COALESCE(SUM(total_reps), 0) AS reps,
                   COALESCE(SUM(duration_minutes), 0) AS duration_min
            FROM workouts
            WHERE user_id = ? AND SUBSTR(workout_date, 1, 10) >= ?
            """,
            (user_id, start_iso),
        ).fetchone()
    return float(row[metric] or 0)


def sync_challenges(db, user_id: int) -> list[str]:
    today_key, week_key, week_start, week_end = _period_keys()
    challenges = db.execute(
        """
        SELECT * FROM challenges
        WHERE is_active = 1 AND (user_id IS NULL OR user_id = ?)
        ORDER BY challenge_type ASC, id ASC
        """,
        (user_id,),
    ).fetchall()

    newly_completed = []
    now_str = utc_now_str()

    for ch in challenges:
        ctype = ch["challenge_type"]
        if ctype == "daily":
            pkey = today_key
            cur_val = _query_metric_in_range(db, user_id, ch["metric"], today_key, today_key)
        elif ctype == "weekly":
            pkey = week_key
            cur_val = _query_metric_in_range(db, user_id, ch["metric"], week_start, week_end)
        else:
            pkey = "custom"
            start_day = (ch["created_at"] or today_key)[:10]
            cur_val = _query_metric_in_range(db, user_id, ch["metric"], start_day, None)

        target = float(ch["target_value"])
        existing = db.execute(
            """
            SELECT * FROM challenge_progress
            WHERE user_id = ? AND challenge_id = ? AND period_key = ?
            """,
            (user_id, ch["id"], pkey),
        ).fetchone()

        already_done = bool(existing and existing["completed"])
        is_done = already_done or (cur_val >= target)
        completed_at = existing["completed_at"] if existing else None
        xp_awarded = existing["xp_awarded"] if existing else 0

        if is_done and not already_done:
            completed_at = now_str
            xp_awarded = int(ch["xp_reward"])
            award_xp(
                db,
                user_id,
                "challenge",
                f"challenge:{ch['id']}:{pkey}",
                xp_awarded,
                f"Challenge Completed: {ch['title']} ({pkey})",
            )
            newly_completed.append(ch["title"])

        if existing:
            db.execute(
                """
                UPDATE challenge_progress
                SET current_value = ?, target_value = ?, completed = ?, completed_at = ?,
                    xp_awarded = ?, updated_at = ?
                WHERE id = ?
                """,
                (cur_val, target, 1 if is_done else 0, completed_at, xp_awarded, now_str, existing["id"]),
            )
        else:
            db.execute(
                """
                INSERT INTO challenge_progress
                    (user_id, challenge_id, period_key, current_value, target_value, completed, completed_at, xp_awarded, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, ch["id"], pkey, cur_val, target, 1 if is_done else 0, completed_at, xp_awarded, now_str),
            )
    return newly_completed


def get_player_profile(db, user_id: int) -> dict:
    total_xp = db.execute(
        "SELECT COALESCE(SUM(xp_amount), 0) AS xp FROM xp_transactions WHERE user_id = ?",
        (user_id,),
    ).fetchone()["xp"]
    lvl = calculate_level_info(total_xp)
    snap = _user_metric_snapshot(db, user_id)
    total_ach = db.execute("SELECT COUNT(*) AS c FROM achievements").fetchone()["c"]
    unlocked_ach = db.execute(
        "SELECT COUNT(*) AS c FROM user_achievements WHERE user_id = ?", (user_id,)
    ).fetchone()["c"]
    ch_done = db.execute(
        "SELECT COUNT(*) AS c FROM challenge_progress WHERE user_id = ? AND completed = 1",
        (user_id,),
    ).fetchone()["c"]
    return {
        **lvl,
        "total_workouts": snap["total_workouts"],
        "total_volume": snap["total_volume_kg"],
        "total_prs": snap["total_prs"],
        "current_streak": snap["current_streak"],
        "best_streak": snap["best_streak"],
        "weekly_active_days": snap["weekly_active_days"],
        "unlocked_achievements": int(unlocked_ach),
        "total_achievements": int(total_ach),
        "active_challenges_completed": int(ch_done),
    }


def get_user_stats(db, user_id: int) -> tuple[dict, list[str], dict]:
    snap = _user_metric_snapshot(db, user_id)
    today = datetime.now(timezone.utc).date()

    cat_counts = {"gym": 0, "bodyweight": 0, "cardio": 0}
    for r in db.execute(
        "SELECT category, COUNT(*) AS c FROM workouts WHERE user_id = ? GROUP BY category",
        (user_id,),
    ).fetchall():
        if r["category"] in cat_counts:
            cat_counts[r["category"]] = int(r["c"])

    total_w = max(snap["total_workouts"], 1)
    cat_pct = {k: int(round((v / total_w) * 100)) for k, v in cat_counts.items()}

    weekly_series = []
    current_week_start = today - timedelta(days=today.weekday())
    raw_week_counts = []
    for i in range(7, -1, -1):
        ws = current_week_start - timedelta(weeks=i)
        we = ws + timedelta(days=6)
        c = db.execute(
            """
            SELECT COUNT(*) AS c FROM workouts
            WHERE user_id = ? AND SUBSTR(workout_date, 1, 10) >= ? AND SUBSTR(workout_date, 1, 10) <= ?
            """,
            (user_id, ws.isoformat(), we.isoformat()),
        ).fetchone()["c"]
        raw_week_counts.append((ws.strftime("%d %b"), int(c)))
    max_wk = max((c for _, c in raw_week_counts), default=1) or 1
    for lbl, c in raw_week_counts:
        weekly_series.append({"label": lbl, "count": c, "height_pct": max(5, int(round((c / max_wk) * 100))) if c else 4})

    avg_per_week = round(sum(c for _, c in raw_week_counts) / 8.0, 1)

    monthly_series = []
    raw_month_counts = []
    y, m = today.year, today.month
    months = []
    for _ in range(6):
        months.append((y, m))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    months.reverse()
    for yy, mm in months:
        prefix = f"{yy:04d}-{mm:02d}"
        c = db.execute(
            "SELECT COUNT(*) AS c FROM workouts WHERE user_id = ? AND SUBSTR(workout_date, 1, 7) = ?",
            (user_id, prefix),
        ).fetchone()["c"]
        lbl = date(yy, mm, 1).strftime("%b")
        raw_month_counts.append((lbl, int(c)))
    max_mo = max((c for _, c in raw_month_counts), default=1) or 1
    for lbl, c in raw_month_counts:
        monthly_series.append({"label": lbl, "count": c, "height_pct": max(5, int(round((c / max_mo) * 100))) if c else 4})

    ex_rows = db.execute(
        """
        SELECT e.id, e.name, e.normalized_name, e.category, w.workout_date,
               MAX(s.weight_kg) AS max_w,
               SUM(s.volume) AS tot_vol,
               SUM(s.reps) AS tot_reps,
               SUM(s.distance_km) AS tot_dist
        FROM exercises e
        JOIN workouts w ON w.id = e.workout_id
        JOIN workout_sets s ON s.exercise_id = e.id
        WHERE e.user_id = ?
        GROUP BY e.id, e.name, e.normalized_name, e.category, w.workout_date
        ORDER BY w.workout_date ASC
        """,
        (user_id,),
    ).fetchall()

    ex_progress = defaultdict(list)
    norm_to_display = {}
    for r in ex_rows:
        norm = r["normalized_name"]
        norm_to_display[norm] = r["name"]
        if r["category"] == "cardio" and float(r["tot_dist"] or 0) > 0:
            val = round(float(r["tot_dist"]), 2)
            lbl_val = f"{val}km"
        elif float(r["max_w"] or 0) > 0:
            val = round(float(r["max_w"]), 1)
            lbl_val = f"{val}kg"
        else:
            val = int(r["tot_reps"] or 0)
            lbl_val = f"{val}r"
        ex_progress[norm].append({
            "date": (r["workout_date"] or "")[5:10],
            "metric_value": val,
            "label_value": lbl_val,
        })

    progress_by_display = {norm_to_display[norm]: pts[-10:] for norm, pts in ex_progress.items()}
    exercise_names = sorted(progress_by_display.keys())

    stats_summary = {
        "total_workouts": snap["total_workouts"],
        "total_duration_min": snap["total_duration_min"],
        "total_sets": snap["total_sets"],
        "total_reps": snap["total_reps"],
        "total_volume": snap["total_volume_kg"],
        "total_cardio_km": snap["total_cardio_km"],
        "current_streak": snap["current_streak"],
        "best_streak": snap["best_streak"],
        "avg_per_week": avg_per_week,
        "cat_counts": cat_counts,
        "cat_pct": cat_pct,
        "weekly_series": weekly_series,
        "monthly_series": monthly_series,
    }
    return stats_summary, exercise_names, progress_by_display


# ==============================================================================
# NATURAL-LANGUAGE WORKOUT PARSER (DETERMINISTIC + AI-ENHANCED)
# ==============================================================================
def _guess_exercise_category(name: str, has_weight: bool, has_distance: bool) -> str:
    low = (name or "").lower()
    if has_distance or any(k in low for k in CARDIO_KEYWORDS):
        return "cardio"
    if not has_weight and any(k in low for k in BODYWEIGHT_KEYWORDS):
        return "bodyweight"
    return "gym"


def _extract_workout_date(text: str) -> str:
    now = datetime.now(timezone.utc)
    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if iso_match:
        return f"{iso_match.group(1)}T{now.strftime('%H:%M')}"
    low = text.lower()
    if "yesterday" in low:
        return (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    return now.strftime("%Y-%m-%dT%H:%M")


def _extract_title_from_text(text: str, exercises: list[dict], primary_cat: str) -> str:
    m = re.search(
        r"\b(?:trained|did|worked out|hit|finished)\s+([a-zA-Z\s&/]{2,28}?)(?:\s+(?:today|yesterday|this morning|tonight)|[.,;!]|$)",
        text,
        re.IGNORECASE,
    )
    if m:
        candidate = m.group(1).strip().title()
        if candidate and not re.search(r"\d", candidate):
            return f"{candidate} Workout"
    if len(exercises) == 1:
        return exercises[0]["name"]
    return {"gym": "Gym Session", "bodyweight": "Bodyweight Session", "cardio": "Cardio Session"}.get(
        primary_cat, "Workout Session"
    )


def parse_natural_language_workout(text: str) -> dict | None:
    """
    Deterministic natural-language workout parser.
    Extracts multiple exercises, sets, reps, weights, cardio distance/duration, and date.
    Never invents missing weights, sets, or reps—flags them in missing_fields.
    """
    raw = (text or "").strip()
    if not raw:
        return None

    low_all = raw.lower()
    # Skip pure questions that aren't describing a workout
    if raw.endswith("?") and not re.search(r"\b(\d+\s*(?:sets?|x|×|km|miles?|mi|kg|lbs?|reps?))\b", low_all):
        return None

    workout_date = _extract_workout_date(raw)
    missing_fields = []
    exercises = []
    total_duration_min = 0

    # Split into candidate clauses by newline, semicolon, comma, period, or " and "
    cleaned = re.sub(
        r"^(?:i\s+)?(?:trained|did|hit|finished|logged|completed)\s+[a-zA-Z\s&/]{2,30}?(?:today|yesterday)?[.,:;!]?\s*",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    clauses = [
        c.strip(" .;-")
        for c in re.split(r"[\n;,.]+|\band\b", cleaned, flags=re.IGNORECASE)
        if c and c.strip(" .;-")
    ]

    for clause in clauses:
        clow = clause.lower()

        # Pattern A: Cardio distance/duration e.g. "ran 5 km in 28 minutes", "cycling 10km 30 min"
        dist_m = re.search(r"(\d+(?:\.\d+)?)\s*(km|kilometers?|kilometres?|mi|miles?)\b", clow)
        dur_m = re.search(r"(\d+(?:\.\d+)?)\s*(min|mins|minutes?|hr|hrs|hours?|sec|secs|seconds?)\b", clow)
        if dist_m or (dur_m and any(k in clow for k in CARDIO_KEYWORDS)):
            dist_km = 0.0
            if dist_m:
                val = float(dist_m.group(1))
                unit = dist_m.group(2)
                dist_km = round(val * 1.60934, 2) if unit.startswith("mi") else round(val, 2)
            dur_sec = 0
            if dur_m:
                dval = float(dur_m.group(1))
                dunit = dur_m.group(2)
                if dunit.startswith("hr") or dunit.startswith("hour"):
                    dur_sec = int(dval * 3600)
                elif dunit.startswith("sec"):
                    dur_sec = int(dval)
                else:
                    dur_sec = int(dval * 60)
                total_duration_min += max(1, dur_sec // 60)
            else:
                missing_fields.append("Cardio duration not specified")
            if not dist_m:
                missing_fields.append("Cardio distance not specified")

            name_guess = "Running"
            for kw in CARDIO_KEYWORDS:
                if kw in clow:
                    name_guess = "Running" if kw in ("run", "running", "jog", "jogging") else kw.title()
                    break
            exercises.append({
                "name": name_guess,
                "category": "cardio",
                "rest_seconds": 0,
                "sets": [{
                    "reps": 0,
                    "weight_kg": 0.0,
                    "distance_km": dist_km,
                    "duration_seconds": dur_sec,
                }],
            })
            continue

        # Pattern B: Sets & reps e.g. "Lat pulldown 3 sets of 12 at 40 kg" or "Bench press 4x8 80kg"
        sr_m = re.search(
            r"(?P<sets>\d+)\s*(?:sets?\s*(?:of|x|×)?\s*|[x×]\s*)(?P<reps>\d+)\s*(?:reps?)?",
            clause,
            re.IGNORECASE,
        )
        weight_m = re.search(
            r"(?:@|at|with|for)?\s*(\d+(?:\.\d+)?)\s*(kg|kgs|kilograms?|lb|lbs|pounds?)\b",
            clause,
            re.IGNORECASE,
        )

        if sr_m:
            num_sets = max(1, min(20, int(sr_m.group("sets"))))
            num_reps = max(0, min(5000, int(sr_m.group("reps"))))
            weight_kg = 0.0
            has_weight = False
            if weight_m:
                wval = float(weight_m.group(1))
                wunit = weight_m.group(2).lower()
                weight_kg = round(wval * 0.453592, 1) if wunit.startswith(("lb", "pound")) else round(wval, 2)
                has_weight = True

            # Extract exercise name before the sets/reps match
            name_part = clause[: sr_m.start()].strip(" :-@")
            name_part = re.sub(r"^(?:then|also|did|performed|completed)\s+", "", name_part, flags=re.IGNORECASE).strip()
            if not name_part:
                name_part = re.sub(sr_m.group(0), "", clause).strip(" :-@")
                if weight_m:
                    name_part = re.sub(re.escape(weight_m.group(0)), "", name_part).strip(" :-@")
            if not name_part:
                continue

            ex_name = " ".join(w.capitalize() for w in name_part.split())[:80]
            ex_cat = _guess_exercise_category(ex_name, has_weight, False)
            if ex_cat == "gym" and not has_weight:
                missing_fields.append(f"Weight not specified for {ex_name}")

            sets_list = [
                {"reps": num_reps, "weight_kg": weight_kg, "distance_km": 0.0, "duration_seconds": 0}
                for _ in range(num_sets)
            ]
            exercises.append({
                "name": ex_name,
                "category": ex_cat,
                "rest_seconds": 60 if ex_cat != "gym" else 90,
                "sets": sets_list,
            })

    if not exercises:
        return None

    cats = [e["category"] for e in exercises]
    primary_cat = max(set(cats), key=cats.count)
    title = _extract_title_from_text(raw, exercises, primary_cat)

    total_sets = sum(len(e["sets"]) for e in exercises)
    total_reps = sum(s["reps"] for e in exercises for s in e["sets"])
    total_vol = round(sum(s["reps"] * s["weight_kg"] for e in exercises for s in e["sets"]), 2)
    total_dist = round(sum(s["distance_km"] for e in exercises for s in e["sets"]), 2)
    est_xp = calculate_workout_xp(primary_cat, total_duration_min, total_sets, total_reps, total_vol, total_dist)

    if total_duration_min == 0:
        missing_fields.append("Total workout duration (minutes) not specified")

    return {
        "title": title,
        "category": primary_cat,
        "workout_date": workout_date,
        "duration_minutes": total_duration_min,
        "notes": raw[:500],
        "submission_token": uuid.uuid4().hex,
        "exercises": exercises,
        "missing_fields": list(dict.fromkeys(missing_fields)),
        "estimated_volume": total_vol,
        "estimated_xp": est_xp,
    }


# ==============================================================================
# AI SENPAI CONFIGURATION & PERSONALIZED PROVIDER CALLER
# ==============================================================================
def _ai_config() -> dict:
    api_key = (
        os.environ.get("AI_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    ).strip()
    groq_api_key = os.environ.get("GROQ_API_KEY", "").strip()
    provider = os.environ.get("AI_PROVIDER", "").strip().lower()
    if not provider:
        if api_key:
            provider = "openai" if api_key.startswith("sk-") else "gemini"
        elif groq_api_key:
            provider = "groq"
    if provider == "groq" and not groq_api_key and api_key:
        # Preserve compatibility with deployments that intentionally put the Groq key in AI_API_KEY.
        groq_api_key, api_key = api_key, ""
    if provider == "groq":
        default_model = "openai/gpt-oss-20b"
        model = os.environ.get("GROQ_MODEL", default_model).strip() or default_model
    else:
        default_model = "gpt-4o-mini" if provider == "openai" else "gemini-3.5-flash-lite"
        model = os.environ.get("AI_MODEL", default_model).strip() or default_model
    api_base = os.environ.get("AI_API_BASE", "https://api.openai.com/v1").strip().rstrip("/")
    try:
        read_timeout = float(os.environ.get("AI_TIMEOUT_SECONDS", "15"))
    except ValueError:
        read_timeout = 15.0
    read_timeout = max(5.0, min(30.0, read_timeout))
    return {
        "configured": bool(api_key or groq_api_key),
        "api_key": api_key,
        "groq_api_key": groq_api_key,
        "provider": provider or ("groq" if groq_api_key else "gemini"),
        "model": model,
        "api_base": api_base,
        "connect_timeout": 5.0,
        "read_timeout": read_timeout,
    }


def _sanitize_log_text(text: str, secret: str = "", max_len: int = 240) -> str:
    """Safely truncate and redact any API keys or secrets before writing to logs."""
    cleaned = str(text or "")
    if secret:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = re.sub(r"(AIza[0-9A-Za-z_-]{10,}|sk-[0-9A-Za-z_-]{10,})", "[REDACTED]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


def _check_ai_rate_limit(user_id: str) -> bool:
    now = time.monotonic()
    bucket = _ai_rate_buckets[str(user_id)]
    while bucket and (now - bucket[0]) > _AI_RATE_WINDOW_SEC:
        bucket.popleft()
    if len(bucket) >= _AI_RATE_MAX_REQ:
        return False
    bucket.append(now)
    return True


def build_senpai_context(db, user_id: int) -> str:
    profile = get_player_profile(db, user_id)
    prefs = get_user_preferences(db, user_id)
    recent = db.execute(
        """
        SELECT id, title, category, workout_date, duration_minutes,
               total_sets, total_reps, total_volume, total_distance_km
        FROM workouts WHERE user_id = ?
        ORDER BY workout_date DESC LIMIT 10
        """,
        (user_id,),
    ).fetchall()
    prs = db.execute(
        """
        SELECT exercise_name, record_type, record_value, unit
        FROM personal_records WHERE user_id = ?
        ORDER BY achieved_at DESC LIMIT 10
        """,
        (user_id,),
    ).fetchall()

    lines = [
        f"Player Level: {profile['level']} ({profile['rank']}), Total Workouts: {profile['total_workouts']}, "
        f"Current Streak: {profile['current_streak']}d, Best Streak: {profile['best_streak']}d, "
        f"Weekly Active Days: {profile['weekly_active_days']}/7, Total Volume: {profile['total_volume']:.0f} kg.",
        f"User Preferences: Goal={prefs['fitness_goal']}, Experience={prefs['experience_level']}, "
        f"Target={prefs['weekly_target_days']} days/week, Notes={prefs['notes'] or 'none'}.",
    ]
    if recent:
        lines.append("Recent Logged Workouts:")
        for w in recent:
            ex_names = [
                r["name"]
                for r in db.execute(
                    "SELECT name FROM exercises WHERE workout_id = ? ORDER BY position ASC",
                    (w["id"],),
                ).fetchall()
            ]
            lines.append(
                f"- {w['workout_date'][:10]} | {w['title']} ({w['category']}) | {w['duration_minutes']}m | "
                f"{w['total_sets']} sets, {w['total_reps']} reps, {w['total_volume']:.0f}kg vol, "
                f"{w['total_distance_km']:.2f}km | Exercises: {', '.join(ex_names) or 'none'}"
            )
    else:
        lines.append("Recent Logged Workouts: None logged yet.")

    if prs:
        lines.append("Top Personal Records:")
        for p in prs:
            lines.append(f"- {p['exercise_name']}: {p['record_type']} = {p['record_value']:g} {p['unit']}")
    return "\n".join(lines)


def _extract_json_block(text: str) -> dict | None:
    if not text:
        return None
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = m.group(1) if m else text.strip()
    try:
        obj = json.loads(candidate)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def _sanitize_ai_workout_preview(raw_obj: dict, source_text: str) -> dict | None:
    if not isinstance(raw_obj, dict):
        return None
    raw_exs = raw_obj.get("exercises")
    if not isinstance(raw_exs, list) or not raw_exs:
        return None

    exercises = []
    for ex in raw_exs[:30]:
        if not isinstance(ex, dict):
            continue
        name = str(ex.get("name") or "").strip()[:80]
        if not name:
            continue
        cat = str(ex.get("category") or "gym").strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "gym"
        raw_sets = ex.get("sets")
        if not isinstance(raw_sets, list) or not raw_sets:
            continue
        sets_clean = []
        for s in raw_sets[:30]:
            if not isinstance(s, dict):
                continue
            sets_clean.append({
                "reps": max(0, min(5000, int(float(s.get("reps") or 0)))),
                "weight_kg": round(max(0.0, min(2000.0, float(s.get("weight_kg") or 0))), 2),
                "distance_km": round(max(0.0, min(500.0, float(s.get("distance_km") or 0))), 3),
                "duration_seconds": max(0, min(86400, int(float(s.get("duration_seconds") or 0)))),
            })
        if sets_clean:
            exercises.append({
                "name": name,
                "category": cat,
                "rest_seconds": max(0, min(1800, int(float(ex.get("rest_seconds") or 60)))),
                "sets": sets_clean,
            })

    if not exercises:
        return None

    cat = str(raw_obj.get("category") or exercises[0]["category"]).strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = exercises[0]["category"]
    wdate = str(raw_obj.get("workout_date") or "").strip()
    if _parse_date_only(wdate) is None:
        wdate = _extract_workout_date(source_text)
    elif len(wdate) == 10:
        wdate = f"{wdate}T{datetime.now(timezone.utc).strftime('%H:%M')}"

    dur = max(0, min(1440, int(float(raw_obj.get("duration_minutes") or 0))))
    total_sets = sum(len(e["sets"]) for e in exercises)
    total_reps = sum(s["reps"] for e in exercises for s in e["sets"])
    total_vol = round(sum(s["reps"] * s["weight_kg"] for e in exercises for s in e["sets"]), 2)
    total_dist = round(sum(s["distance_km"] for e in exercises for s in e["sets"]), 2)
    missing = [str(x)[:120] for x in (raw_obj.get("missing_fields") or []) if x]

    return {
        "title": str(raw_obj.get("title") or "Workout Session").strip()[:80],
        "category": cat,
        "workout_date": wdate,
        "duration_minutes": dur,
        "notes": source_text[:500],
        "submission_token": uuid.uuid4().hex,
        "exercises": exercises,
        "missing_fields": missing,
        "estimated_volume": total_vol,
        "estimated_xp": calculate_workout_xp(cat, dur, total_sets, total_reps, total_vol, total_dist),
    }


def _gemini_thinking_config(model_name: str) -> dict | None:
    low = (model_name or "").lower()
    if "2.5" in low:
        return {"thinkingBudget": 0}
    if any(tag in low for tag in ("flash", "gemini-3", "gemini-4")):
        return {"thinkingLevel": "low"}
    return None


def _call_groq_senpai(system_prompt: str, user_payload: str, api_key: str, model: str, timeout: float = 15.0) -> tuple[bool, str, int]:
    """Call Groq's OpenAI-compatible chat-completions endpoint."""
    try:
        started = time.monotonic()
        resp = _http_session.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_payload},
                ],
                "temperature": 0.4,
                "max_tokens": 700,
                "response_format": {"type": "json_object"},
            },
            timeout=(5.0, max(5.0, min(30.0, timeout))),
        )
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if not resp.ok:
            detail = _sanitize_log_text(resp.text, api_key, max_len=220)
            app.logger.warning(
                "AI Senpai Groq error model=%s status=%s elapsed_ms=%d detail=%s",
                model, resp.status_code, elapsed_ms, detail,
            )
            return False, "", resp.status_code
        data = resp.json()
        choices = data.get("choices") or []
        message = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
        content = (message or {}).get("content") if isinstance(message, dict) else ""
        content = str(content or "").strip()
        if not content:
            app.logger.warning("AI Senpai Groq returned empty content model=%s", model)
            return False, "", 502
        app.logger.info("AI Senpai Groq ok model=%s elapsed_ms=%d", model, elapsed_ms)
        return True, content, 200
    except requests.Timeout:
        app.logger.warning("AI Senpai Groq timeout model=%s", model)
        return False, "", 504
    except (requests.RequestException, ValueError, TypeError, IndexError, AttributeError) as exc:
        app.logger.warning(
            "AI Senpai Groq request/response error model=%s err=%s",
            model, _sanitize_log_text(type(exc).__name__, api_key),
        )
        return False, "", 502


def call_ai_senpai(prompt: str, context_text: str | None = None) -> tuple[bool, str, dict | None, int]:
    """
    Calls configured AI provider (Gemini or OpenAI) for coaching + structured workout extraction.
    Returns (ok, reply_text, optional_workout_preview, http_status).
    """
    cfg = _ai_config()
    if not cfg["configured"]:
        return False, "AI Senpai coaching requires AI_API_KEY in server environment variables.", None, 503

    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    system_prompt = (
        f"You are AI Senpai, the AI-first fitness coach inside RepQuest. Today's UTC date is {today_iso}. "
        "Always respond with a valid JSON object matching this exact schema:\n"
        '{"reply": "concise helpful message", "workout_preview": null OR {'
        '"title": "string", "category": "gym|bodyweight|cardio", "workout_date": "YYYY-MM-DDTHH:MM", '
        '"duration_minutes": 0, "missing_fields": ["string"], "exercises": [{'
        '"name": "string", "category": "gym|bodyweight|cardio", "rest_seconds": 60, '
        '"sets": [{"reps": 0, "weight_kg": 0, "distance_km": 0, "duration_seconds": 0}]}]}}\n'
        "RULES:\n"
        "1. If the user is describing a completed workout, populate workout_preview accurately and ask them to confirm.\n"
        "2. NEVER invent missing sets, reps, weights, distances, or durations. Put 0 for missing numbers and list them in missing_fields.\n"
        "3. Never invent past workouts or PRs not in the provided USER WORKOUT DATA SUMMARY.\n"
        "4. Provide general fitness guidance only—never medical diagnosis or treatment."
    )
    user_payload = prompt
    if context_text:
        user_payload = f"USER WORKOUT DATA SUMMARY (actual database records):\n{context_text}\n\nUSER MESSAGE:\n{prompt}"

    connect_t = cfg["connect_timeout"]
    read_t = cfg["read_timeout"]
    started_at = time.monotonic()
    deadline = started_at + max(24.0, read_t + 10.0)
    raw_text = ""

    if cfg["provider"] == "groq":
        ok, raw_text, groq_status = _call_groq_senpai(
            system_prompt, user_payload, cfg["groq_api_key"], cfg["model"], read_t,
        )
        if not ok:
            if groq_status == 429:
                return False, "AI Senpai has reached Groq's current usage limit. Please try again later.", None, 429
            if groq_status == 504:
                return False, "AI Senpai timed out waiting for Groq. Please try again.", None, 504
            return False, "AI Senpai is temporarily unable to reach its AI provider. Please try again later.", None, 503
    elif cfg["provider"] == "openai":
        try:
            t0 = time.monotonic()
            resp = _http_session.post(
                f"{cfg['api_base']}/chat/completions",
                headers={
                    "Authorization": f"Bearer {cfg['api_key']}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": cfg["model"],
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                    "temperature": 0.4,
                    "max_tokens": 700,
                    "response_format": {"type": "json_object"},
                },
                timeout=(connect_t, read_t),
            )
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if not resp.ok:
                snippet = _sanitize_log_text(resp.text, cfg["api_key"])
                app.logger.warning(
                    "AI Senpai OpenAI error model=%s status=%s elapsed_ms=%d body=%s",
                    cfg["model"], resp.status_code, elapsed_ms, snippet,
                )
                status_out = 429 if resp.status_code == 429 else 502
                return False, "AI Senpai encountered a provider error. Please try again shortly.", None, status_out
            raw_text = (resp.json().get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        except requests.Timeout:
            app.logger.warning("AI Senpai OpenAI timeout model=%s timeout=%.1fs", cfg["model"], read_t)
            return False, "AI Senpai timed out waiting for a response. Please try again.", None, 504
        except requests.RequestException as exc:
            app.logger.warning(
                "AI Senpai OpenAI network error model=%s err=%s",
                cfg["model"], _sanitize_log_text(str(exc), cfg["api_key"]),
            )
            return False, "Unable to reach the AI service right now. Please try again later.", None, 502
    else:
        candidate_models = list(dict.fromkeys([
            cfg["model"],
            "gemini-3.5-flash-lite",
            "gemini-flash-latest",
        ]))
        retryable_statuses = {500, 502, 503, 504}
        last_status = None
        last_err_msg = ""
        timed_out = False

        for model_name in candidate_models:
            if time.monotonic() >= deadline:
                timed_out = True
                break

            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:generateContent"
            )
            gen_config: dict = {
                "maxOutputTokens": 700,
                "responseMimeType": "application/json",
            }
            thinking_cfg = _gemini_thinking_config(model_name)
            if thinking_cfg:
                gen_config["thinkingConfig"] = thinking_cfg

            body = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
                "generationConfig": gen_config,
            }

            max_attempts = 2
            attempt = 0
            compat_retried = False

            while attempt < max_attempts:
                remaining = deadline - time.monotonic()
                if remaining <= 1.5:
                    timed_out = True
                    break

                attempt_read_t = min(read_t, max(3.0, remaining))
                attempt += 1
                t0 = time.monotonic()

                try:
                    resp = _http_session.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "x-goog-api-key": cfg["api_key"],
                        },
                        json=body,
                        timeout=(min(connect_t, attempt_read_t), attempt_read_t),
                    )
                except requests.Timeout as exc:
                    elapsed_ms = int((time.monotonic() - t0) * 1000)
                    timed_out = True
                    app.logger.warning(
                        "AI Senpai Gemini timeout model=%s attempt=%d/%d elapsed_ms=%d err=%s",
                        model_name, attempt, max_attempts, elapsed_ms,
                        _sanitize_log_text(type(exc).__name__, cfg["api_key"]),
                    )
                    if attempt < max_attempts and (deadline - time.monotonic()) > 4.0:
                        time.sleep(0.8 * attempt)
                        continue
                    break
                except requests.RequestException as exc:
                    elapsed_ms = int((time.monotonic() - t0) * 1000)
                    app.logger.warning(
                        "AI Senpai Gemini network error model=%s attempt=%d/%d elapsed_ms=%d err=%s",
                        model_name, attempt, max_attempts, elapsed_ms,
                        _sanitize_log_text(f"{type(exc).__name__}: {exc}", cfg["api_key"]),
                    )
                    if attempt < max_attempts and (deadline - time.monotonic()) > 4.0:
                        time.sleep(0.8 * attempt)
                        continue
                    last_status = 502
                    last_err_msg = "Gemini network request failed"
                    break

                elapsed_ms = int((time.monotonic() - t0) * 1000)

                if resp.ok:
                    data = resp.json()
                    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    raw_text = "\n".join(
                        p.get("text", "") for p in parts if p.get("text") and not p.get("thought")
                    ).strip()
                    if not raw_text:
                        raw_text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                    app.logger.info(
                        "AI Senpai Gemini ok model=%s status=%s elapsed_ms=%d",
                        model_name, resp.status_code, elapsed_ms,
                    )
                    break

                last_status = resp.status_code
                try:
                    err_obj = resp.json().get("error") or {}
                    raw_err = err_obj.get("message") or resp.text
                except Exception:
                    raw_err = resp.text
                last_err_msg = _sanitize_log_text(raw_err, cfg["api_key"], max_len=220)

                app.logger.warning(
                    "AI Senpai Gemini error model=%s attempt=%d/%d status=%s elapsed_ms=%d detail=%s",
                    model_name, attempt, max_attempts, last_status, elapsed_ms, last_err_msg,
                )

                # Strip optional config fields if a specific Gemini model rejects them with HTTP 400
                if last_status == 400 and not compat_retried:
                    stripped = False
                    low_err = last_err_msg.lower()
                    if "thinking" in low_err and "thinkingConfig" in body["generationConfig"]:
                        body["generationConfig"].pop("thinkingConfig", None)
                        stripped = True
                    if "responsemimetype" in low_err and "responseMimeType" in body["generationConfig"]:
                        body["generationConfig"].pop("responseMimeType", None)
                        stripped = True
                    if stripped:
                        compat_retried = True
                        attempt -= 1
                        continue

                # Retry transient rate-limit / server errors with bounded backoff
                if last_status in retryable_statuses and attempt < max_attempts:
                    retry_after = 0.0
                    try:
                        retry_after = float(resp.headers.get("Retry-After", "0"))
                    except ValueError:
                        retry_after = 0.0
                    delay = min(max(retry_after, 0.8 * attempt), 2.5)
                    if (deadline - time.monotonic()) > (delay + 3.0):
                        time.sleep(delay)
                        continue
                break

            if raw_text:
                break
            # Fall back to next candidate model only on 404 (model unavailable)
            if last_status != 404:
                break

        # Use Groq only when Gemini is unavailable (quota, transient server/network error, or timeout).
        groq_attempted = False
        groq_status = None
        if (
            not raw_text
            and cfg.get("groq_api_key")
            and (timed_out or last_status in (None, 429, 500, 502, 503, 504))
        ):
            groq_attempted = True
            groq_ok, groq_text, groq_status = _call_groq_senpai(
                system_prompt, user_payload, cfg["groq_api_key"],
                os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b",
                min(read_t, 15.0),
            )
            if groq_ok:
                raw_text = groq_text

        if not raw_text:
            if groq_attempted:
                if groq_status == 429:
                    return False, "Gemini is unavailable and Groq has also reached its current usage limit. Please try again later.", None, 429
                return False, "AI Senpai is temporarily unavailable from both Gemini and Groq. Please try again later.", None, 503
            if timed_out and last_status is None:
                return False, "AI Senpai timed out waiting for Gemini. Please try again in a moment.", None, 504
            if last_status in (400, 401, 403):
                return False, f"AI API key or config error (HTTP {last_status}). Please check AI_API_KEY in Render.", None, 502
            if last_status == 429:
                return False, "AI Senpai rate limit reached (HTTP 429). Please wait a minute and try again.", None, 429
            if last_status in (500, 502, 503, 504):
                return False, f"Gemini service is temporarily busy (HTTP {last_status}). Please try again shortly.", None, 503
            return False, f"AI Senpai error (HTTP {last_status or 'unknown'}). Please try again.", None, 502

    parsed_json = _extract_json_block(raw_text)
    if parsed_json:
        reply_text = str(parsed_json.get("reply") or "").strip() or "I've processed your message."
        preview = _sanitize_ai_workout_preview(parsed_json.get("workout_preview"), prompt)
        return True, reply_text, preview, 200
    if raw_text:
        return True, raw_text, None, 200
    return False, "AI Senpai returned an empty response.", None, 502


# ==============================================================================
# WORKOUT PAYLOAD VALIDATION & TRANSACTIONAL SAVE
# ==============================================================================
def validate_workout_payload(data: dict) -> tuple[dict | None, str | None]:
    title = str(data.get("title") or "").strip()
    category = str(data.get("category") or "").strip().lower()
    workout_date = str(data.get("workout_date") or "").strip()
    notes = str(data.get("notes") or "").strip()[:1000]
    submission_token = str(data.get("submission_token") or "").strip()[:64] or None

    if not title or len(title) > 80:
        return None, "Workout title must be between 1 and 80 characters."
    if category not in VALID_CATEGORIES:
        return None, "Select a valid workout category."
    if not workout_date or _parse_date_only(workout_date) is None:
        return None, "Enter a valid workout date and time."

    try:
        duration_minutes = int(data.get("duration_minutes") or 0)
    except (ValueError, TypeError):
        return None, "Duration must be a whole number of minutes."
    if duration_minutes < 0 or duration_minutes > 1440:
        return None, "Duration must be between 0 and 1440 minutes."

    exercises_raw = data.get("exercises")
    if isinstance(exercises_raw, str):
        try:
            exercises_raw = json.loads(exercises_raw)
        except (ValueError, TypeError):
            return None, "Invalid exercise data submitted."

    if not isinstance(exercises_raw, list) or len(exercises_raw) == 0:
        return None, "Add at least one exercise to your workout."
    if len(exercises_raw) > 40:
        return None, "Maximum 40 exercises per workout."

    parsed_exercises = []
    total_sets = 0
    total_reps = 0
    total_volume = 0.0
    total_distance = 0.0

    for idx, ex in enumerate(exercises_raw):
        if not isinstance(ex, dict):
            return None, "Invalid exercise format."
        ex_name = str(ex.get("name") or "").strip()
        if not ex_name or len(ex_name) > 80:
            return None, f"Exercise #{idx + 1} must have a name (1–80 characters)."
        ex_cat = str(ex.get("category") or category).strip().lower()
        if ex_cat not in VALID_CATEGORIES:
            ex_cat = category
        try:
            rest_sec = max(0, min(1800, int(ex.get("rest_seconds") or 0)))
        except (ValueError, TypeError):
            rest_sec = 60
        ex_notes = str(ex.get("notes") or "").strip()[:200]
        raw_sets = ex.get("sets")
        if not isinstance(raw_sets, list) or len(raw_sets) == 0:
            return None, f"Exercise '{ex_name}' must have at least one set."
        if len(raw_sets) > 30:
            return None, f"Exercise '{ex_name}' exceeds 30 sets."

        clean_sets = []
        for s_idx, s in enumerate(raw_sets, 1):
            if not isinstance(s, dict):
                return None, "Invalid set entry."
            try:
                reps = max(0, min(5000, int(s.get("reps") or 0)))
                weight_kg = round(max(0.0, min(2000.0, float(s.get("weight_kg") or 0))), 2)
                distance_km = round(max(0.0, min(500.0, float(s.get("distance_km") or 0))), 3)
                duration_sec = max(0, min(86400, int(s.get("duration_seconds") or 0)))
            except (ValueError, TypeError):
                return None, f"Invalid numbers in set #{s_idx} of '{ex_name}'."

            vol = round(reps * weight_kg, 2)
            total_sets += 1
            total_reps += reps
            total_volume += vol
            total_distance += distance_km
            clean_sets.append({
                "set_number": s_idx,
                "reps": reps,
                "weight_kg": weight_kg,
                "distance_km": distance_km,
                "duration_seconds": duration_sec,
                "rest_seconds": rest_sec,
                "volume": vol,
            })

        parsed_exercises.append({
            "name": ex_name,
            "normalized_name": normalize_exercise_name(ex_name),
            "category": ex_cat,
            "rest_seconds": rest_sec,
            "notes": ex_notes,
            "position": idx,
            "sets": clean_sets,
        })

    return {
        "title": title,
        "category": category,
        "workout_date": workout_date,
        "duration_minutes": duration_minutes,
        "notes": notes,
        "submission_token": submission_token,
        "total_sets": total_sets,
        "total_reps": total_reps,
        "total_volume": round(total_volume, 2),
        "total_distance_km": round(total_distance, 3),
        "exercises": parsed_exercises,
    }, None


def parse_workout_form(form_data) -> tuple[dict | None, str | None]:
    return validate_workout_payload({
        "title": form_data.get("title"),
        "category": form_data.get("category"),
        "workout_date": form_data.get("workout_date"),
        "duration_minutes": form_data.get("duration_minutes"),
        "notes": form_data.get("notes"),
        "submission_token": form_data.get("submission_token"),
        "exercises": form_data.get("exercises_json") or "[]",
    })


def save_new_workout(db, uid: int, parsed: dict) -> tuple[dict, bool]:
    """
    Saves a validated workout transactionally with duplicate prevention & RPG updates.
    Returns (result_dict, was_duplicate).
    """
    if parsed["submission_token"]:
        dup = db.execute(
            "SELECT id, xp_awarded FROM workouts WHERE user_id = ? AND submission_token = ?",
            (uid, parsed["submission_token"]),
        ).fetchone()
        if dup:
            return {
                "workout_id": dup["id"],
                "xp_awarded": dup["xp_awarded"],
                "new_prs": 0,
                "new_achievements": [],
                "new_challenges": [],
                "message": "This workout was already saved (duplicate XP prevented).",
            }, True

    xp = calculate_workout_xp(
        parsed["category"],
        parsed["duration_minutes"],
        parsed["total_sets"],
        parsed["total_reps"],
        parsed["total_volume"],
        parsed["total_distance_km"],
    )
    now_str = utc_now_str()

    workout_id = db.insert_and_get_id(
        """
        INSERT INTO workouts
            (user_id, title, category, workout_date, duration_minutes,
             total_volume, total_sets, total_reps, total_distance_km,
             notes, submission_token, xp_awarded, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uid,
            parsed["title"],
            parsed["category"],
            parsed["workout_date"],
            parsed["duration_minutes"],
            parsed["total_volume"],
            parsed["total_sets"],
            parsed["total_reps"],
            parsed["total_distance_km"],
            parsed["notes"],
            parsed["submission_token"],
            xp,
            now_str,
            now_str,
        ),
    )

    affected_norms = set()
    for ex in parsed["exercises"]:
        affected_norms.add(ex["normalized_name"])
        ex_id = db.insert_and_get_id(
            """
            INSERT INTO exercises
                (workout_id, user_id, name, normalized_name, category, rest_seconds, notes, position)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workout_id,
                uid,
                ex["name"],
                ex["normalized_name"],
                ex["category"],
                ex["rest_seconds"],
                ex["notes"],
                ex["position"],
            ),
        )
        for s in ex["sets"]:
            db.execute(
                """
                INSERT INTO workout_sets
                    (exercise_id, workout_id, user_id, set_number, reps,
                     weight_kg, distance_km, duration_seconds, rest_seconds, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ex_id,
                    workout_id,
                    uid,
                    s["set_number"],
                    s["reps"],
                    s["weight_kg"],
                    s["distance_km"],
                    s["duration_seconds"],
                    s["rest_seconds"],
                    s["volume"],
                ),
            )

    award_xp(db, uid, "workout", f"workout:{workout_id}", xp, f"Workout Completed: {parsed['title']}")
    new_prs = recalculate_personal_records(db, uid, affected_norms, trigger_workout_id=workout_id)
    new_achs = evaluate_achievements(db, uid)
    new_chs = sync_challenges(db, uid)
    db.commit()

    msg = f"Workout '{parsed['title']}' saved! +{xp} XP earned."
    if new_prs:
        msg += f" {new_prs} new PR{'s' if new_prs > 1 else ''}!"
    if new_achs:
        msg += f" Unlocked: {', '.join(new_achs)}."
    if new_chs:
        msg += f" Challenge complete: {', '.join(new_chs)}."

    return {
        "workout_id": workout_id,
        "xp_awarded": xp,
        "new_prs": new_prs,
        "new_achievements": new_achs,
        "new_challenges": new_chs,
        "message": msg,
    }, False


def _load_workout_exercises(db, workout_id: int, user_id: int) -> list[dict]:
    ex_rows = db.execute(
        "SELECT * FROM exercises WHERE workout_id = ? AND user_id = ? ORDER BY position ASC, id ASC",
        (workout_id, user_id),
    ).fetchall()
    result = []
    for ex in ex_rows:
        sets = [
            dict(s)
            for s in db.execute(
                "SELECT * FROM workout_sets WHERE exercise_id = ? AND user_id = ? ORDER BY set_number ASC, id ASC",
                (ex["id"], user_id),
            ).fetchall()
        ]
        item = dict(ex)
        item["sets"] = sets
        result.append(item)
    return result


# ==============================================================================
# STATIC ASSETS, SERVICE WORKER, SECURITY HEADERS & CONTEXT
# ==============================================================================
@app.get("/static/<path:filename>")
def static(filename):
    content = STATIC_ASSETS.get(filename)
    if content is None:
        abort(404)
    content_type = guess_type(filename)[0] or "application/octet-stream"
    if filename.endswith(".svg"):
        content_type = "image/svg+xml"
    elif filename.endswith(".json"):
        content_type = "application/manifest+json"
    is_text = content_type.startswith("text/") or content_type in (
        "application/javascript",
        "image/svg+xml",
        "application/manifest+json",
    )
    resp = Response(content, content_type=content_type + "; charset=utf-8" if is_text else content_type)
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.get("/sw.js")
def service_worker():
    response = Response(SERVICE_WORKER, content_type="application/javascript; charset=utf-8")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    # Allow camera & microphone on same origin only when user explicitly activates Voice/Camera Mode
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(self), geolocation=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if request.is_secure or app.config.get("SESSION_COOKIE_SECURE"):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    try:
        is_authenticated = current_user.is_authenticated
    except Exception:
        is_authenticated = False
    if is_authenticated and not request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


@app.teardown_appcontext
def teardown_db(exception=None):
    close_db()


@app.context_processor
def inject_globals():
    return {
        "current_year": datetime.now(timezone.utc).year,
        "active_nav": "",
    }


# ==============================================================================
# AUTH & CORE ROUTES
# ==============================================================================
@app.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not username or len(username) < 3 or len(username) > 24:
            flash("Username must be between 3 and 24 characters.", "error")
        elif not all(ch.isalnum() or ch in "_-" for ch in username):
            flash("Username can contain letters, numbers, underscores and hyphens only.", "error")
        elif not email or len(email) > 254 or "@" not in email:
            flash("Enter a valid email address.", "error")
        elif len(password) < 10:
            flash("Use a password with at least 10 characters.", "error")
        else:
            db = get_db()
            try:
                user_id = db.insert_and_get_id(
                    "INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (username, email, generate_password_hash(password), utc_now_str()),
                )
                db.commit()
                login_user(User(user_id, username, email, None), remember=True)
                flash("Account created. Welcome to RepQuest!", "success")
                return redirect(url_for("dashboard"))
            except Exception as exc:
                db.rollback()
                if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                    flash("That username or email is already registered.", "error")
                else:
                    app.logger.exception("Registration failed")
                    flash("We couldn't create your account. Please try again.", "error")
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        identity = request.form.get("identity", "").strip().lower()
        password = request.form.get("password", "")
        row = get_db().execute(
            "SELECT id, username, email, password_hash, created_at FROM users WHERE LOWER(email) = ? OR LOWER(username) = ?",
            (identity, identity),
        ).fetchone()
        if row is None or not check_password_hash(row["password_hash"], password):
            flash("Incorrect username/email or password.", "error")
        else:
            login_user(User(row["id"], row["username"], row["email"], row["created_at"]), remember=True)
            flash("Welcome back.", "success")
            return redirect(url_for("dashboard"))
    return render_template("auth.html", mode="login")


@app.post("/logout")
@login_required
def logout():
    logout_user()
    flash("You have signed out.", "info")
    return redirect(url_for("index"))


def _load_recent_chat(db, uid: int, limit: int = 20) -> list[dict]:
    rows = db.execute(
        "SELECT id, role, content, created_at FROM ai_messages WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (uid, limit),
    ).fetchall()
    return [dict(r) for r in reversed(rows)]


@app.get("/dashboard")
@login_required
def dashboard():
    db = get_db()
    uid = int(current_user.id)
    sync_challenges(db, uid)
    db.commit()
    profile = get_player_profile(db, uid)
    prefs = get_user_preferences(db, uid)
    chat_messages = _load_recent_chat(db, uid, limit=14)
    recent_workouts = db.execute(
        "SELECT * FROM workouts WHERE user_id = ? ORDER BY workout_date DESC, id DESC LIMIT 5",
        (uid,),
    ).fetchall()
    xp_history = db.execute(
        "SELECT * FROM xp_transactions WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 8",
        (uid,),
    ).fetchall()
    cfg = _ai_config()
    ai_label = f"{cfg['provider'].upper()} ({cfg['model']})" if cfg["configured"] else ""
    backend, _ = get_database_backend()
    return render_template(
        "dashboard.html",
        active_nav="dashboard",
        profile=profile,
        prefs=prefs,
        chat_messages=chat_messages,
        recent_workouts=recent_workouts,
        xp_history=xp_history,
        ai_configured=cfg["configured"],
        ai_provider_label=ai_label,
        db_backend_label="PostgreSQL" if backend == "postgres" else "SQLite",
    )


# ==============================================================================
# AI SENPAI & AUTOMATIC WORKOUT CONFIRMATION API
# ==============================================================================
@app.get("/senpai")
@login_required
def senpai():
    db = get_db()
    uid = int(current_user.id)
    cfg = _ai_config()
    ai_label = f"{cfg['provider'].upper()} ({cfg['model']})" if cfg["configured"] else ""
    return render_template(
        "senpai.html",
        active_nav="senpai",
        ai_configured=cfg["configured"],
        ai_provider_label=ai_label,
        chat_messages=_load_recent_chat(db, uid, limit=30),
        prefs=get_user_preferences(db, uid),
    )


@app.post("/senpai/clear")
@login_required
def clear_senpai_chat():
    db = get_db()
    db.execute("DELETE FROM ai_messages WHERE user_id = ?", (int(current_user.id),))
    db.commit()
    flash("AI Senpai conversation history cleared.", "info")
    return redirect(request.referrer or url_for("dashboard"))


@app.post("/api/senpai")
@login_required
def api_senpai():
    if not _check_ai_rate_limit(current_user.id):
        return jsonify({"error": "Rate limit reached (15 requests per 10 minutes). Please wait a bit before asking again."}), 429

    payload = request.get_json(silent=True) or {}
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        return jsonify({"error": "Please enter a workout or question for AI Senpai."}), 400
    if len(prompt) > 1200:
        return jsonify({"error": "Message is too long (maximum 1200 characters)."}), 400

    db = get_db()
    uid = int(current_user.id)
    cfg = _ai_config()

    # Always attempt deterministic local workout parsing as a reliable baseline
    local_preview = parse_natural_language_workout(prompt)
    reply_text = ""
    workout_preview = None

    if cfg["configured"]:
        context_text = build_senpai_context(db, uid)
        ok, ai_reply, ai_preview, ai_status = call_ai_senpai(prompt, context_text=context_text)
        if ok:
            reply_text = ai_reply
            workout_preview = ai_preview or local_preview
        elif local_preview:
            reply_text = (
                "I parsed your workout locally while the AI service was temporarily unavailable. "
                "Review the preview below and tap Confirm & Save."
            )
            workout_preview = local_preview
        else:
            return jsonify({"error": ai_reply}), ai_status
    else:
        if local_preview:
            ex_summary = ", ".join(
                f"{e['name']} ({len(e['sets'])} set{'s' if len(e['sets']) != 1 else ''})"
                for e in local_preview["exercises"]
            )
            reply_text = (
                f"Got it! I extracted: {ex_summary}. "
                "Review the structured preview below, adjust any missing details, and tap Confirm & Save to earn XP."
            )
            workout_preview = local_preview
        else:
            reply_text = (
                "AI Senpai's coaching chat requires AI_API_KEY in your Render environment variables. "
                "You can still log workouts in plain English right now—for example: "
                '"I trained back today. Lat pulldown 3 sets of 12 at 40 kg, seated rows 3 sets of 10 at 35 kg."'
            )

    # Persist conversation messages in the database
    now_str = utc_now_str()
    db.execute(
        "INSERT INTO ai_messages (user_id, role, content, workout_preview_json, created_at) VALUES (?, 'user', ?, NULL, ?)",
        (uid, prompt, now_str),
    )
    db.execute(
        "INSERT INTO ai_messages (user_id, role, content, workout_preview_json, created_at) VALUES (?, 'assistant', ?, ?, ?)",
        (uid, reply_text, json.dumps(workout_preview) if workout_preview else None, now_str),
    )
    db.commit()

    return jsonify({"reply": reply_text, "workout_preview": workout_preview}), 200


@app.post("/api/workouts/confirm")
@login_required
def api_confirm_workout():
    payload = request.get_json(silent=True) or {}
    parsed, err = validate_workout_payload(payload)
    if err:
        return jsonify({"error": err}), 400

    db = get_db()
    uid = int(current_user.id)
    try:
        result, was_dup = save_new_workout(db, uid, parsed)
        if not was_dup:
            db.execute(
                "INSERT INTO ai_messages (user_id, role, content, workout_preview_json, created_at) VALUES (?, 'assistant', ?, NULL, ?)",
                (uid, result["message"], utc_now_str()),
            )
            db.commit()
        return jsonify({**result, "duplicate": was_dup}), 200
    except Exception:
        db.rollback()
        app.logger.exception("Failed to confirm AI workout")
        return jsonify({"error": "Could not save workout. Please try again."}), 500


# ==============================================================================
# WORKOUT TRACKER ROUTES (MANUAL & HISTORY)
# ==============================================================================
@app.get("/workouts")
@login_required
def workouts():
    db = get_db()
    uid = int(current_user.id)
    category = (request.args.get("category") or "").strip().lower()
    if category in VALID_CATEGORIES:
        workout_list = db.execute(
            "SELECT * FROM workouts WHERE user_id = ? AND category = ? ORDER BY workout_date DESC, id DESC",
            (uid, category),
        ).fetchall()
    else:
        category = ""
        workout_list = db.execute(
            "SELECT * FROM workouts WHERE user_id = ? ORDER BY workout_date DESC, id DESC",
            (uid,),
        ).fetchall()

    logged_exercises = [
        r["name"]
        for r in db.execute(
            "SELECT MAX(name) AS name FROM exercises WHERE user_id = ? GROUP BY normalized_name ORDER BY name ASC",
            (uid,),
        ).fetchall()
    ]
    return render_template(
        "workouts.html",
        active_nav="workouts",
        workout_list=workout_list,
        active_category=category,
        logged_exercises=logged_exercises,
    )


@app.route("/workouts/new", methods=["GET", "POST"])
@login_required
def new_workout():
    uid = int(current_user.id)
    default_date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")

    if request.method == "POST":
        parsed, err = parse_workout_form(request.form)
        if err:
            flash(err, "error")
            return render_template(
                "workout_form.html",
                active_nav="workouts",
                is_edit=False,
                workout=request.form,
                default_date=default_date,
                submission_token=request.form.get("submission_token") or uuid.uuid4().hex,
                initial_exercises_json=request.form.get("exercises_json") or "[]",
            ), 400

        db = get_db()
        try:
            result, was_dup = save_new_workout(db, uid, parsed)
            flash(result["message"], "info" if was_dup else "success")
            return redirect(url_for("workout_detail", workout_id=result["workout_id"]))
        except Exception:
            db.rollback()
            app.logger.exception("Failed to save workout")
            flash("Could not save workout. Please try again.", "error")

    return render_template(
        "workout_form.html",
        active_nav="workouts",
        is_edit=False,
        workout=None,
        default_date=default_date,
        submission_token=uuid.uuid4().hex,
        initial_exercises_json="[]",
    )


@app.get("/workouts/<int:workout_id>")
@login_required
def workout_detail(workout_id):
    db = get_db()
    uid = int(current_user.id)
    workout = db.execute(
        "SELECT * FROM workouts WHERE id = ? AND user_id = ?",
        (workout_id, uid),
    ).fetchone()
    if workout is None:
        abort(404)
    exercises = _load_workout_exercises(db, workout_id, uid)
    return render_template(
        "workout_detail.html",
        active_nav="workouts",
        workout=workout,
        exercises=exercises,
    )


@app.route("/workouts/<int:workout_id>/edit", methods=["GET", "POST"])
@login_required
def edit_workout(workout_id):
    db = get_db()
    uid = int(current_user.id)
    workout = db.execute(
        "SELECT * FROM workouts WHERE id = ? AND user_id = ?",
        (workout_id, uid),
    ).fetchone()
    if workout is None:
        abort(404)

    if request.method == "POST":
        parsed, err = parse_workout_form(request.form)
        if err:
            flash(err, "error")
            return render_template(
                "workout_form.html",
                active_nav="workouts",
                is_edit=True,
                workout=request.form,
                default_date=workout["workout_date"],
                submission_token=workout["submission_token"] or uuid.uuid4().hex,
                initial_exercises_json=request.form.get("exercises_json") or "[]",
            ), 400

        xp = calculate_workout_xp(
            parsed["category"],
            parsed["duration_minutes"],
            parsed["total_sets"],
            parsed["total_reps"],
            parsed["total_volume"],
            parsed["total_distance_km"],
        )

        try:
            old_norms = {
                r["normalized_name"]
                for r in db.execute(
                    "SELECT normalized_name FROM exercises WHERE workout_id = ? AND user_id = ?",
                    (workout_id, uid),
                ).fetchall()
            }
            db.execute(
                """
                UPDATE workouts
                SET title = ?, category = ?, workout_date = ?, duration_minutes = ?,
                    total_volume = ?, total_sets = ?, total_reps = ?, total_distance_km = ?,
                    notes = ?, xp_awarded = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    parsed["title"],
                    parsed["category"],
                    parsed["workout_date"],
                    parsed["duration_minutes"],
                    parsed["total_volume"],
                    parsed["total_sets"],
                    parsed["total_reps"],
                    parsed["total_distance_km"],
                    parsed["notes"],
                    xp,
                    utc_now_str(),
                    workout_id,
                    uid,
                ),
            )
            db.execute("DELETE FROM exercises WHERE workout_id = ? AND user_id = ?", (workout_id, uid))
            affected_norms = set(old_norms)

            for ex in parsed["exercises"]:
                affected_norms.add(ex["normalized_name"])
                ex_id = db.insert_and_get_id(
                    """
                    INSERT INTO exercises
                        (workout_id, user_id, name, normalized_name, category, rest_seconds, notes, position)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        workout_id,
                        uid,
                        ex["name"],
                        ex["normalized_name"],
                        ex["category"],
                        ex["rest_seconds"],
                        ex["notes"],
                        ex["position"],
                    ),
                )
                for s in ex["sets"]:
                    db.execute(
                        """
                        INSERT INTO workout_sets
                            (exercise_id, workout_id, user_id, set_number, reps,
                             weight_kg, distance_km, duration_seconds, rest_seconds, volume)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ex_id,
                            workout_id,
                            uid,
                            s["set_number"],
                            s["reps"],
                            s["weight_kg"],
                            s["distance_km"],
                            s["duration_seconds"],
                            s["rest_seconds"],
                            s["volume"],
                        ),
                    )

            award_xp(
                db,
                uid,
                "workout",
                f"workout:{workout_id}",
                xp,
                f"Workout Completed: {parsed['title']}",
                update_if_exists=True,
            )
            recalculate_personal_records(db, uid, affected_norms)
            evaluate_achievements(db, uid)
            sync_challenges(db, uid)
            db.commit()
            flash("Workout updated.", "success")
            return redirect(url_for("workout_detail", workout_id=workout_id))
        except Exception:
            db.rollback()
            app.logger.exception("Failed to update workout %s", workout_id)
            flash("Could not update workout. Please try again.", "error")

    exercises = _load_workout_exercises(db, workout_id, uid)
    return render_template(
        "workout_form.html",
        active_nav="workouts",
        is_edit=True,
        workout=workout,
        default_date=workout["workout_date"],
        submission_token=workout["submission_token"] or uuid.uuid4().hex,
        initial_exercises_json=json.dumps(exercises),
    )


@app.post("/workouts/<int:workout_id>/delete")
@login_required
def delete_workout(workout_id):
    db = get_db()
    uid = int(current_user.id)
    workout = db.execute(
        "SELECT id FROM workouts WHERE id = ? AND user_id = ?",
        (workout_id, uid),
    ).fetchone()
    if workout is None:
        abort(404)
    try:
        affected_norms = {
            r["normalized_name"]
            for r in db.execute(
                "SELECT normalized_name FROM exercises WHERE workout_id = ? AND user_id = ?",
                (workout_id, uid),
            ).fetchall()
        }
        db.execute("DELETE FROM workouts WHERE id = ? AND user_id = ?", (workout_id, uid))
        db.execute(
            "DELETE FROM xp_transactions WHERE user_id = ? AND source_type = 'workout' AND source_key = ?",
            (uid, f"workout:{workout_id}"),
        )
        recalculate_personal_records(db, uid, affected_norms)
        sync_challenges(db, uid)
        db.commit()
        flash("Workout deleted.", "info")
    except Exception:
        db.rollback()
        app.logger.exception("Failed to delete workout %s", workout_id)
        flash("Could not delete workout.", "error")
    return redirect(url_for("workouts"))


@app.get("/exercise-history")
@login_required
def exercise_history():
    db = get_db()
    uid = int(current_user.id)
    name = (request.args.get("name") or "").strip()
    norm = normalize_exercise_name(name)
    if not norm:
        return redirect(url_for("workouts"))

    rows = db.execute(
        """
        SELECT e.id AS ex_id, e.name, w.id AS workout_id, w.title AS workout_title, w.workout_date
        FROM exercises e
        JOIN workouts w ON w.id = e.workout_id
        WHERE e.user_id = ? AND e.normalized_name = ?
        ORDER BY w.workout_date DESC, e.id DESC
        """,
        (uid, norm),
    ).fetchall()

    sessions = []
    display_name = name
    for r in rows:
        display_name = r["name"]
        sets = db.execute(
            "SELECT * FROM workout_sets WHERE exercise_id = ? AND user_id = ? ORDER BY set_number ASC",
            (r["ex_id"], uid),
        ).fetchall()
        sessions.append({
            "workout_id": r["workout_id"],
            "workout_title": r["workout_title"],
            "workout_date": r["workout_date"],
            "sets": sets,
            "total_reps": sum(int(s["reps"]) for s in sets),
            "max_weight": max((float(s["weight_kg"]) for s in sets), default=0),
            "total_volume": sum(float(s["volume"]) for s in sets),
            "total_distance": sum(float(s["distance_km"]) for s in sets),
        })

    prs = db.execute(
        "SELECT * FROM personal_records WHERE user_id = ? AND normalized_name = ? ORDER BY record_type ASC",
        (uid, norm),
    ).fetchall()

    return render_template(
        "exercise_history.html",
        active_nav="workouts",
        exercise_name=display_name,
        sessions=sessions,
        prs=prs,
    )


# ==============================================================================
# ACHIEVEMENTS, CHALLENGES, STATISTICS & PREFERENCES
# ==============================================================================
@app.get("/achievements")
@login_required
def achievements():
    db = get_db()
    uid = int(current_user.id)
    evaluate_achievements(db, uid)
    db.commit()

    snap = _user_metric_snapshot(db, uid)
    all_ach = db.execute("SELECT * FROM achievements ORDER BY id ASC").fetchall()
    unlocked_map = {
        r["achievement_id"]: r["unlocked_at"]
        for r in db.execute(
            "SELECT achievement_id, unlocked_at FROM user_achievements WHERE user_id = ?",
            (uid,),
        ).fetchall()
    }

    items = []
    for a in all_ach:
        cur = float(snap.get(a["metric"], 0))
        target = float(a["target_value"])
        unlocked = a["id"] in unlocked_map
        pct = 100 if unlocked else min(99, int(round((cur / target) * 100))) if target > 0 else 0
        items.append({
            "title": a["title"],
            "description": a["description"],
            "icon": a["icon"],
            "xp_reward": a["xp_reward"],
            "unlocked": unlocked,
            "unlocked_at": unlocked_map.get(a["id"], ""),
            "percent": pct,
            "current_display": f"{cur:,.0f}" if cur >= 10 else f"{cur:g}",
            "target_display": f"{target:,.0f}" if target >= 10 else f"{target:g}",
        })

    return render_template(
        "achievements.html",
        active_nav="achievements",
        achievements_list=items,
        unlocked_count=len(unlocked_map),
    )


@app.get("/challenges")
@login_required
def challenges():
    db = get_db()
    uid = int(current_user.id)
    sync_challenges(db, uid)
    db.commit()

    today_key, week_key, _, _ = _period_keys()
    rows = db.execute(
        """
        SELECT c.*, cp.current_value, cp.completed, cp.completed_at, cp.period_key
        FROM challenges c
        LEFT JOIN challenge_progress cp
          ON cp.challenge_id = c.id
         AND cp.user_id = ?
         AND cp.period_key = CASE c.challenge_type
             WHEN 'daily' THEN ?
             WHEN 'weekly' THEN ?
             ELSE 'custom'
         END
        WHERE c.is_active = 1 AND (c.user_id IS NULL OR c.user_id = ?)
        ORDER BY c.id ASC
        """,
        (uid, today_key, week_key, uid),
    ).fetchall()

    daily_list, weekly_list, custom_list = [], [], []
    for r in rows:
        cur = float(r["current_value"] or 0)
        target = float(r["target_value"])
        unit = METRIC_UNITS.get(r["metric"], "")
        completed = bool(r["completed"])
        pct = 100 if completed else min(99, int(round((cur / target) * 100))) if target > 0 else 0
        item = {
            "id": r["id"],
            "title": r["title"],
            "description": r["description"],
            "xp_reward": r["xp_reward"],
            "created_at": r["created_at"] or "",
            "completed": completed,
            "percent": pct,
            "current_display": f"{cur:,.1f} {unit}" if cur % 1 else f"{int(cur):,} {unit}",
            "target_display": f"{target:,.1f} {unit}" if target % 1 else f"{int(target):,} {unit}",
        }
        if r["challenge_type"] == "daily":
            daily_list.append(item)
        elif r["challenge_type"] == "weekly":
            weekly_list.append(item)
        else:
            custom_list.append(item)

    completed_history = db.execute(
        """
        SELECT c.title, c.challenge_type, cp.period_key, cp.xp_awarded, cp.completed_at
        FROM challenge_progress cp
        JOIN challenges c ON c.id = cp.challenge_id
        WHERE cp.user_id = ? AND cp.completed = 1
        ORDER BY cp.completed_at DESC, cp.id DESC
        LIMIT 25
        """,
        (uid,),
    ).fetchall()

    return render_template(
        "challenges.html",
        active_nav="challenges",
        today_key=today_key,
        week_key=week_key,
        daily_challenges=daily_list,
        weekly_challenges=weekly_list,
        custom_challenges=custom_list,
        completed_history=completed_history,
    )


@app.post("/challenges/custom")
@login_required
def create_custom_challenge():
    db = get_db()
    uid = int(current_user.id)
    title = (request.form.get("title") or "").strip()
    metric = (request.form.get("metric") or "").strip()
    description = (request.form.get("description") or "").strip()[:200]
    try:
        target_value = float(request.form.get("target_value") or 0)
    except ValueError:
        target_value = 0

    if not title or len(title) > 80:
        flash("Challenge title must be between 1 and 80 characters.", "error")
        return redirect(url_for("challenges"))
    if metric not in VALID_METRICS:
        flash("Select a valid challenge metric.", "error")
        return redirect(url_for("challenges"))
    if target_value <= 0 or target_value > 1_000_000:
        flash("Target value must be greater than 0.", "error")
        return redirect(url_for("challenges"))

    db.execute(
        """
        INSERT INTO challenges (user_id, code, title, description, challenge_type, metric, target_value, xp_reward, is_active, created_at)
        VALUES (?, NULL, ?, ?, 'custom', ?, ?, 150, 1, ?)
        """,
        (uid, title, description or f"Reach {target_value:g} {METRIC_UNITS[metric]}", metric, target_value, utc_now_str()),
    )
    sync_challenges(db, uid)
    db.commit()
    flash("Custom personal challenge created.", "success")
    return redirect(url_for("challenges"))


@app.post("/challenges/<int:challenge_id>/delete")
@login_required
def delete_custom_challenge(challenge_id):
    db = get_db()
    uid = int(current_user.id)
    row = db.execute(
        "SELECT id FROM challenges WHERE id = ? AND user_id = ? AND challenge_type = 'custom'",
        (challenge_id, uid),
    ).fetchone()
    if row is None:
        abort(404)
    db.execute("DELETE FROM challenges WHERE id = ? AND user_id = ?", (challenge_id, uid))
    db.commit()
    flash("Custom challenge deleted.", "info")
    return redirect(url_for("challenges"))


@app.get("/stats")
@login_required
def stats():
    db = get_db()
    uid = int(current_user.id)
    stats_summary, exercise_names, ex_progress = get_user_stats(db, uid)
    personal_records = db.execute(
        "SELECT * FROM personal_records WHERE user_id = ? ORDER BY achieved_at DESC, exercise_name ASC",
        (uid,),
    ).fetchall()
    return render_template(
        "stats.html",
        active_nav="stats",
        stats=stats_summary,
        exercise_names=exercise_names,
        exercise_progress_json=json.dumps(ex_progress),
        personal_records=personal_records,
    )


@app.post("/preferences")
@login_required
def save_preferences():
    db = get_db()
    uid = int(current_user.id)
    goal = (request.form.get("fitness_goal") or "general_fitness").strip()
    level = (request.form.get("experience_level") or "beginner").strip()
    notes = (request.form.get("notes") or "").strip()[:200]
    try:
        days = max(1, min(7, int(request.form.get("weekly_target_days") or 4)))
    except ValueError:
        days = 4
    if goal not in VALID_GOALS:
        goal = "general_fitness"
    if level not in VALID_LEVELS:
        level = "beginner"

    now_str = utc_now_str()
    existing = db.execute("SELECT user_id FROM user_preferences WHERE user_id = ?", (uid,)).fetchone()
    if existing:
        db.execute(
            """
            UPDATE user_preferences
            SET fitness_goal = ?, experience_level = ?, weekly_target_days = ?, notes = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (goal, level, days, notes, now_str, uid),
        )
    else:
        db.execute(
            """
            INSERT INTO user_preferences (user_id, fitness_goal, experience_level, preferred_unit, weekly_target_days, notes, updated_at)
            VALUES (?, ?, ?, 'kg', ?, ?, ?)
            """,
            (uid, goal, level, days, notes, now_str),
        )
    db.commit()
    flash("Training preferences saved.", "success")
    return redirect(url_for("privacy"))


@app.route("/privacy", methods=["GET", "POST"])
def privacy():
    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("Sign in to manage your account.", "error")
            return redirect(url_for("login"))
        password = request.form.get("password", "")
        row = get_db().execute(
            "SELECT password_hash FROM users WHERE id = ?", (current_user.id,)
        ).fetchone()
        if row is None or not check_password_hash(row["password_hash"], password):
            flash("Password didn't match. Your account was not deleted.", "error")
            return redirect(url_for("privacy"))
        db = get_db()
        db.execute("DELETE FROM users WHERE id = ?", (current_user.id,))
        db.commit()
        logout_user()
        flash("Your RepQuest account and all training data have been deleted.", "success")
        return redirect(url_for("index"))

    prefs = get_user_preferences(get_db(), int(current_user.id)) if current_user.is_authenticated else {}
    return render_template("privacy.html", prefs=prefs)


@app.get("/health")
def health():
    backend, _ = get_database_backend()
    return {"status": "ok", "database": backend}, 200


# ==============================================================================
# SAFE ERROR HANDLERS
# ==============================================================================
def render_error_page(code, message):
    if request.path.startswith("/api/"):
        return jsonify({"error": message, "code": code}), code
    try:
        return render_template("error.html", code=code, message=message), code
    except Exception:
        app.logger.exception("Failed to render error.html for status %s", code)
        safe_message = escape(message)
        fallback_html = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{code} — RepQuest</title>"
            "<style>body{margin:0;min-height:100vh;display:grid;place-items:center;"
            "background:#09090d;color:#f4f4f6;font-family:Inter,system-ui,sans-serif;padding:24px}"
            ".card{max-width:480px;width:100%;padding:30px;text-align:center;border-radius:12px;"
            "background:#121218;border:1px solid #292932}h1{font-size:56px;margin:12px 0;color:#ff304b}"
            "p{color:#92929f;font-size:14px;margin-bottom:24px}"
            "a{display:inline-block;padding:12px 20px;border-radius:7px;background:#ff304b;"
            "color:#fff;text-decoration:none;font-weight:700;font-size:13px}</style></head>"
            f"<body><section class='card'><h1>{code}</h1><p>{safe_message}</p>"
            "<a href='/'>Return home</a></section></body></html>"
        )
        return Response(fallback_html, status=code, content_type="text/html; charset=utf-8")


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    return render_error_page(400, "Your session expired or the form token was invalid. Please refresh and try again.")


@app.errorhandler(400)
def bad_request(error):
    return render_error_page(400, "Bad request. Please check your input and try again.")


@app.errorhandler(403)
def forbidden(error):
    return render_error_page(403, "You don't have permission to access this page.")


@app.errorhandler(404)
def not_found(error):
    return render_error_page(404, "This page doesn't exist.")


@app.errorhandler(405)
def method_not_allowed(error):
    return render_error_page(405, "That action is not allowed here.")


@app.errorhandler(413)
def request_too_large(error):
    return render_error_page(413, "The submitted request is too large.")


@app.errorhandler(500)
def server_error(error):
    app.logger.exception("Unhandled server error")
    return render_error_page(500, "Something went wrong. Please try again.")


if os.environ.get("RENDER") and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY must be configured in production.")

with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
