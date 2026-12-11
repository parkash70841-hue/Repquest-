import os
from datetime import datetime, timezone, timedelta
from mimetypes import guess_type

from flask import Flask, Response, abort, flash, redirect, request, url_for
from flask.templating import render_template
from jinja2 import DictLoader
from markupsafe import escape
from flask_login import (
    LoginManager, UserMixin, current_user, login_required,
    login_user, logout_user
)
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

from database import close_db, get_db, init_db

# RepQuest is intentionally packaged into three source files:
# main.py (routes + embedded HTML/CSS/JS/PWA assets), database.py, requirements.txt.
TEMPLATES = {'auth.html': '{% extends "base.html" %}\n{% block title %}{{ \'Create account\' if mode == \'register\' else \'Sign in\' }} — RepQuest{% endblock %}\n{% block content %}\n<section class="auth-wrap">\n  <div class="auth-heading">\n    <div class="eyebrow"><span class="pulse"></span> PLAYER ACCESS</div>\n    <h1>{{ \'CREATE YOUR\' if mode == \'register\' else \'WELCOME\' }}<br><span class="gradient-text">{{ \'ACCOUNT.\' if mode == \'register\' else \'BACK.\' }}</span></h1>\n    <p>{{ \'Your progression starts with a profile.\' if mode == \'register\' else \'Continue building your next level.\' }}</p>\n  </div>\n  <form class="panel auth-form" method="post" autocomplete="on">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    {% if mode == \'register\' %}\n      <label for="username">Username</label>\n      <input id="username" name="username" type="text" minlength="3" maxlength="24" pattern="[A-Za-z0-9_-]+" placeholder="e.g. iron_om" autocomplete="username" required>\n      <label for="email">Email address</label>\n      <input id="email" name="email" type="email" maxlength="254" placeholder="you@example.com" autocomplete="email" required>\n      <label for="password">Password</label>\n      <input id="password" name="password" type="password" minlength="10" placeholder="At least 10 characters" autocomplete="new-password" required>\n      <button class="button primary full" type="submit">Create account <span>↗</span></button>\n      <p class="form-switch">Already registered? <a href="{{ url_for(\'login\') }}">Sign in</a></p>\n    {% else %}\n      <label for="identity">Username or email</label>\n      <input id="identity" name="identity" type="text" placeholder="Username or email" autocomplete="username" required>\n      <label for="password">Password</label>\n      <input id="password" name="password" type="password" placeholder="Your password" autocomplete="current-password" required>\n      <button class="button primary full" type="submit">Sign in <span>↗</span></button>\n      <p class="form-switch">New here? <a href="{{ url_for(\'register\') }}">Create an account</a></p>\n    {% endif %}\n  </form>\n</section>\n{% endblock %}\n', 'base.html': '<!doctype html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n  <meta name="theme-color" content="#09090d">\n  <meta name="description" content="Train, earn XP and level up with RepQuest.">\n  <link rel="manifest" href="{{ url_for(\'static\', filename=\'manifest.json\') }}">\n  <link rel="icon" href="{{ url_for(\'static\', filename=\'icons/icon-192.svg\') }}" type="image/svg+xml">\n  <link rel="stylesheet" href="{{ url_for(\'static\', filename=\'css/style.css\') }}">\n  <title>{% block title %}RepQuest{% endblock %}</title>\n</head>\n<body>\n  <div class="ambient ambient-one"></div>\n  <div class="ambient ambient-two"></div>\n  <header class="topbar">\n    <a class="brand" href="{{ url_for(\'index\') }}">\n      <span class="brand-mark">R</span>\n      <span>REP<span class="accent">QUEST</span></span>\n    </a>\n    {% if current_user.is_authenticated %}\n      <div class="top-user">\n        <span class="online-dot"></span>\n        <span>{{ current_user.username }}</span>\n        <form method="post" action="{{ url_for(\'logout\') }}" class="logout-form">\n          <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n          <button class="text-button" type="submit">Sign out</button>\n        </form>\n      </div>\n    {% else %}\n      <a class="text-button" href="{{ url_for(\'login\') }}">Sign in</a>\n    {% endif %}\n  </header>\n\n  <main class="page">\n    {% with messages = get_flashed_messages(with_categories=true) %}\n      {% if messages %}\n        <div class="flash-stack">\n          {% for category, message in messages %}\n            <div class="flash {{ category }}">{{ message }}</div>\n          {% endfor %}\n        </div>\n      {% endif %}\n    {% endwith %}\n    {% block content %}{% endblock %}\n  </main>\n\n  <footer class="footer">\n    <div>REPQUEST <span>·</span> BUILD YOUR NEXT LEVEL <span>·</span> {{ current_year }}</div>\n    <div class="footer-credit">Built by <a href="https://www.instagram.com/prksh.fitness/" target="_blank" rel="noopener noreferrer" aria-label="prksh.fitness on Instagram">prksh.fitness\n      <svg class="instagram-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="17.5" cy="6.8" r="1.2" fill="currentColor"/></svg>\n    </a></div>\n    <a class="privacy-link" href="{{ url_for(\'privacy\') }}">Privacy &amp; account controls</a>\n  </footer>\n  <script src="{{ url_for(\'static\', filename=\'js/app.js\') }}" defer></script>\n  {% block scripts %}{% endblock %}\n</body>\n</html>\n', 'dashboard.html': '{% extends "base.html" %}\n{% block title %}Dashboard — RepQuest{% endblock %}\n{% block content %}\n<section class="dashboard-head">\n  <div>\n    <div class="eyebrow"><span class="pulse"></span> PLAYER DASHBOARD</div>\n    <h1>READY TO <span class="gradient-text">RISE?</span></h1>\n    <p>Your training progression starts here, {{ current_user.username }}.</p>\n  </div>\n  <div class="rank-tag">RANK · INITIATE</div>\n</section>\n\n<section class="player-card panel">\n  <div class="player-card-top"><span class="eyebrow">CURRENT PLAYER LEVEL</span><span class="status-chip">ACTIVE</span></div>\n  <div class="player-level-row">\n    <div class="level-orb"><span>01</span><small>LVL</small></div>\n    <div class="level-info"><h2>INITIATE</h2><p>Every rep is a step forward.</p><div class="xp-track"><i></i></div><small>0 / 500 XP TO LEVEL 2</small></div>\n  </div>\n  <div class="player-metrics"><div><strong>0</strong><span>WORKOUTS</span></div><div><strong>0</strong><span>PERSONAL RECORDS</span></div><div><strong>0</strong><span>ACHIEVEMENTS</span></div></div>\n</section>\n\n<div class="section-title"><div><span class="eyebrow">YOUR SYSTEMS</span><h2>PROGRESSION HUB</h2></div></div>\n<article class="senpai-card panel">\n  <div class="senpai-avatar">AI</div>\n  <div class="senpai-copy">\n    <div class="eyebrow">YOUR TRAINING COMPANION</div>\n    <h3>AI SENPAI <span class="coming">PLANNED</span></h3>\n    <p>Get workout suggestions, understand your progress and work through training questions. AI Senpai is not connected yet; it will be added in a later phase.</p>\n    <small>Private-by-design: future AI requests will be limited to the information needed to answer.</small>\n  </div>\n</article>\n<div class="feature-grid">\n  <article class="feature-card panel"><span class="feature-icon">⚔</span><h3>WORKOUTS</h3><p>Log strength, bodyweight and cardio sessions.</p><span class="coming">PHASE 2</span></article>\n  <article class="feature-card panel"><span class="feature-icon">✦</span><h3>ACHIEVEMENTS</h3><p>Unlock milestones as your training develops.</p><span class="coming">PHASE 3</span></article>\n  <article class="feature-card panel"><span class="feature-icon">◈</span><h3>STATISTICS</h3><p>Review your records and training trends.</p><span class="coming">PHASE 4</span></article>\n  <article class="feature-card panel"><span class="feature-icon">⬡</span><h3>CHALLENGES</h3><p>Build consistency with personal goals.</p><span class="coming">PHASE 3</span></article>\n</div>\n<div class="notice panel"><strong>FOUNDATION BUILD</strong><p>Your account is active. Workout logging, XP rewards and AI Senpai are planned next. Your account page is not publicly visible.</p></div>\n{% endblock %}\n', 'error.html': '{% extends "base.html" %}\n{% block title %}{{ code }} — RepQuest{% endblock %}\n{% block content %}\n<section class="error-state panel"><div class="eyebrow">SYSTEM MESSAGE · {{ code }}</div><h1>{{ code }}</h1><p>{{ message }}</p><a class="button primary" href="{{ url_for(\'index\') }}">Return home</a></section>\n{% endblock %}\n', 'landing.html': '{% extends "base.html" %}\n{% block title %}RepQuest — Train. Earn XP. Level Up.{% endblock %}\n{% block content %}\n<section class="hero">\n  <div class="eyebrow"><span class="pulse"></span> YOUR TRAINING. YOUR PROGRESSION.</div>\n  <h1>FORGE YOUR<br><span class="gradient-text">NEXT LEVEL.</span></h1>\n  <p class="hero-copy">Turn every session into progress. Track your strength, earn experience and unlock your next rank.</p>\n  <div class="hero-actions">\n    <a class="button primary" href="{{ url_for(\'register\') }}">Create account <span>↗</span></a>\n    <a class="button secondary" href="{{ url_for(\'login\') }}">Sign in</a>\n  </div>\n  <div class="preview-card">\n    <div class="preview-top"><span class="eyebrow">PLAYER PROFILE</span><span class="rank-tag">RANK · INITIATE</span></div>\n    <div class="preview-main">\n      <div class="level-orb"><span>01</span><small>LVL</small></div>\n      <div class="preview-stats"><strong>THE GRIND STARTS HERE</strong><span>0 / 500 XP TO LEVEL 2</span><div class="xp-track"><i></i></div></div>\n    </div>\n    <div class="preview-bottom"><span>WORKOUTS <b>00</b></span><span>RECORDS <b>00</b></span><span>ACHIEVEMENTS <b>00</b></span></div>\n  </div>\n</section>\n{% endblock %}\n', 'privacy.html': '{% extends "base.html" %}\n{% block title %}Privacy &amp; account controls — RepQuest{% endblock %}\n{% block content %}\n<section class="privacy-wrap">\n  <div class="eyebrow">ACCOUNT &amp; DATA</div>\n  <h1>PRIVACY <span class="gradient-text">CONTROL.</span></h1>\n  <p class="privacy-intro">RepQuest is being built to collect only the information needed to operate your account and fitness features.</p>\n  <article class="panel privacy-panel">\n    <h2>What this version stores</h2>\n    <p>For this initial version, RepQuest stores your username, email address, password hash and account creation date. Passwords are not stored as readable text.</p>\n    <h2>Who can see your information</h2>\n    <p>Your account information is not displayed on a public profile. The app is designed so each signed-in user can access only their own account data.</p>\n    <h2>AI Senpai</h2>\n    <p>AI Senpai is planned but is not connected in this version. No workout or account information is currently sent to an AI provider by RepQuest.</p>\n    <h2>Storage and cookies</h2>\n    <p>RepQuest uses a session cookie to keep you signed in. The service stores account records in its configured database. The service worker caches static app files only, not signed-in pages or personal account data.</p>\n    <h2>Account deletion</h2>\n    <p>You can delete your RepQuest account below. This permanently removes your account record from the active app database. Backups or infrastructure logs, if retained by the hosting provider, may have separate retention periods.</p>\n  </article>\n  {% if current_user.is_authenticated %}\n  <form class="panel delete-panel" method="post" onsubmit="return confirm(\'Delete your RepQuest account? This cannot be undone.\');">\n    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">\n    <h2>Delete my account</h2>\n    <label for="delete-password">Confirm your password</label>\n    <input id="delete-password" name="password" type="password" autocomplete="current-password" required>\n    <button class="button danger full" type="submit">Permanently delete account</button>\n  </form>\n  {% else %}\n  <p class="privacy-signin"><a href="{{ url_for(\'login\') }}">Sign in</a> to manage or delete your account.</p>\n  {% endif %}\n</section>\n{% endblock %}\n'}
STATIC_ASSETS = {'css/style.css': "\n:root{color-scheme:dark;--bg:#09090d;--panel:#121218;--panel2:#181820;--line:#292932;--text:#f4f4f6;--muted:#92929f;--red:#ff304b;--red2:#b90e2b;--gold:#ffca73}\n*{box-sizing:border-box}html{min-height:100%;background:var(--bg)}body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 50% -20%,#2b1019 0,transparent 42%),var(--bg);color:var(--text);font-family:Inter,system-ui,sans-serif;overflow-x:hidden}.ambient{position:fixed;pointer-events:none;filter:blur(90px);opacity:.12;z-index:0;border-radius:50%}.ambient-one{width:220px;height:220px;background:#ff2445;top:20%;left:-160px}.ambient-two{width:180px;height:180px;background:#a50b2c;right:-130px;top:58%}.topbar,.page,.footer{position:relative;z-index:1}.topbar{height:66px;padding:0 max(20px,calc((100% - 1060px)/2));display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #ffffff0d;background:#09090dcc;backdrop-filter:blur(16px)}.brand{display:flex;align-items:center;gap:10px;color:#fff;text-decoration:none;font-weight:900;letter-spacing:1.5px;font-size:14px}.brand-mark{display:grid;place-items:center;width:29px;height:29px;background:linear-gradient(145deg,var(--red),#8c0922);clip-path:polygon(0 0,100% 0,100% 78%,50% 100%,0 78%);font-family:'Barlow Condensed';font-size:21px}.accent{color:var(--red)}.top-user{display:flex;align-items:center;gap:9px;font-size:12px;color:#ccc}.online-dot,.pulse{display:inline-block;width:7px;height:7px;border-radius:50%;background:#ff3854;box-shadow:0 0 12px #ff3854}.logout-form{margin-left:8px}.text-button{border:0;background:none;color:#aaa;text-decoration:none;font:600 12px Inter;cursor:pointer}.text-button:hover{color:#fff}.page{width:min(100% - 36px,960px);margin:0 auto;min-height:calc(100vh - 116px);padding:46px 0 64px}.footer{text-align:center;color:#555563;font-size:9px;letter-spacing:2px;padding:18px 10px 24px}.footer span{color:var(--red);padding:0 5px}.hero{max-width:720px;margin:38px auto 0;text-align:center}.eyebrow{font-size:9px;font-weight:800;letter-spacing:2.1px;color:#aaaab5}.hero h1,.auth-heading h1,.dashboard-head h1{font:900 clamp(48px,10vw,86px)/.9 'Barlow Condensed',Impact,sans-serif;letter-spacing:1px;margin:22px 0 16px}.gradient-text{background:linear-gradient(100deg,#ff6477 0%,#ff304b 48%,#a90829 100%);-webkit-background-clip:text;background-clip:text;color:transparent}.hero-copy{max-width:480px;margin:0 auto;color:var(--muted);font-size:14px;line-height:1.8}.hero-actions{display:flex;justify-content:center;gap:12px;margin:27px 0 34px}.button{min-height:46px;padding:0 20px;display:inline-flex;align-items:center;justify-content:center;gap:16px;border-radius:7px;text-decoration:none;font-size:12px;font-weight:800;letter-spacing:.3px;cursor:pointer;border:1px solid transparent}.button.primary{color:#fff;background:linear-gradient(110deg,#ff3d57,#c00e31);box-shadow:0 8px 24px #e21b3b24}.button.primary:hover{filter:brightness(1.12);transform:translateY(-1px)}.button.secondary{color:#ddd;background:#17171e;border-color:#34343e}.button.full{width:100%;margin-top:12px}.preview-card,.panel{background:linear-gradient(145deg,#17171f,#101016);border:1px solid var(--line);border-radius:12px;box-shadow:0 18px 55px #0003}.preview-card{max-width:510px;margin:0 auto;text-align:left;padding:20px}.preview-top,.player-card-top{display:flex;justify-content:space-between;align-items:center}.rank-tag,.status-chip,.coming{font-size:8px;font-weight:800;letter-spacing:1.3px;color:#ff8292;border:1px solid #ff38544a;background:#ff304b12;padding:7px 9px;border-radius:4px}.preview-main,.player-level-row{display:flex;align-items:center;gap:18px;padding:22px 0}.level-orb{width:76px;height:76px;flex:0 0 76px;border-radius:50%;display:flex;flex-direction:column;align-items:center;justify-content:center;background:radial-gradient(circle,#32101a 0,#171018 65%);border:2px solid #ff405b;box-shadow:0 0 0 5px #ff304b12,0 0 25px #ff304b22}.level-orb span{font:800 31px/.9 'Barlow Condensed';color:#fff}.level-orb small{font-size:7px;letter-spacing:2px;color:#ff7b8d;margin-top:5px}.preview-stats,.level-info{flex:1;min-width:0}.preview-stats strong{display:block;font-size:11px;letter-spacing:1px}.preview-stats>span,.level-info>small{display:block;color:#858592;font-size:8px;letter-spacing:1px;margin-top:8px}.xp-track{height:6px;border-radius:10px;background:#292932;overflow:hidden;margin-top:11px}.xp-track i{display:block;width:0;height:100%;background:linear-gradient(90deg,#ff6477,#d10d32)}.preview-bottom,.player-metrics{border-top:1px solid var(--line);padding-top:16px;display:flex;justify-content:space-between;gap:10px}.preview-bottom span{font-size:8px;color:#888894;letter-spacing:1px}.preview-bottom b{color:#fff;margin-left:5px}.auth-wrap{width:min(100%,430px);margin:15px auto}.auth-heading{text-align:center;margin-bottom:24px}.auth-heading h1{font-size:58px}.auth-heading p,.dashboard-head p{color:var(--muted);font-size:13px}.auth-form{padding:24px}.auth-form label{display:block;color:#c7c7d0;font-size:11px;font-weight:700;margin:0 0 8px}.auth-form input{width:100%;height:46px;border-radius:6px;border:1px solid #34343f;background:#0b0b10;color:#fff;padding:0 13px;font:13px Inter;outline:none;margin-bottom:18px}.auth-form input:focus{border-color:#ff405b;box-shadow:0 0 0 3px #ff304b18}.form-switch{text-align:center;color:#888894;font-size:11px;margin:18px 0 0}.form-switch a{color:#ff6579;text-decoration:none;font-weight:700}.flash-stack{display:grid;gap:8px;margin-bottom:18px}.flash{padding:12px 14px;border-radius:7px;font-size:12px;border:1px solid var(--line);background:#15151c}.flash.error{border-color:#a62a40;color:#ff9aa8}.flash.success{border-color:#286d4d;color:#9de0bd}.flash.info{color:#c7c7d0}.dashboard-head{display:flex;align-items:end;justify-content:space-between;gap:20px;margin:5px 0 25px}.dashboard-head h1{font-size:58px;margin:13px 0 8px}.dashboard-head p{margin:0}.player-card{padding:22px 24px}.player-level-row{padding:25px 0}.level-info h2{font:800 25px 'Barlow Condensed';letter-spacing:1px;margin:0}.level-info p{font-size:11px;color:var(--muted);margin:5px 0}.player-metrics>div{display:flex;flex-direction:column;gap:5px}.player-metrics strong{font:800 23px 'Barlow Condensed'}.player-metrics span{font-size:8px;letter-spacing:1px;color:#858592}.section-title{margin:31px 0 14px}.section-title h2{font:800 24px 'Barlow Condensed';letter-spacing:1px;margin:5px 0}.feature-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}.feature-card{padding:18px;min-height:155px;position:relative}.feature-icon{font-size:23px;color:#ff5068}.feature-card h3{font:800 18px 'Barlow Condensed';letter-spacing:1px;margin:12px 0 5px}.feature-card p,.notice p{font-size:11px;line-height:1.6;color:#92929f;margin:0;max-width:290px}.coming{display:inline-block;margin-top:13px;font-size:7px;padding:5px 7px}.notice{margin-top:14px;padding:17px 19px;border-color:#5b2933}.notice strong{font-size:9px;letter-spacing:1.5px;color:#ff8797}.notice p{margin-top:7px}.error-state{max-width:480px;margin:40px auto;padding:30px;text-align:center}.error-state h1{font:900 65px 'Barlow Condensed';margin:15px 0}.error-state p{color:var(--muted);font-size:13px;margin-bottom:24px}\n@media(max-width:560px){.page{padding-top:32px}.topbar{height:60px}.hero{margin-top:25px}.hero h1{font-size:64px}.hero-copy{font-size:12px}.preview-card{padding:16px}.preview-bottom span{font-size:7px}.dashboard-head{display:block}.dashboard-head .rank-tag{display:inline-block;margin-top:12px}.dashboard-head h1{font-size:52px}.player-card{padding:17px}.level-orb{width:67px;height:67px;flex-basis:67px}.player-metrics span{font-size:7px}.feature-grid{gap:9px}.feature-card{padding:14px;min-height:160px}.top-user{font-size:10px}.logout-form{margin-left:0}.text-button{font-size:10px}}\n@media(prefers-reduced-motion:no-preference){.panel,.button{transition:transform .18s ease,filter .18s ease}.feature-card:hover{transform:translateY(-2px);border-color:#5a3039}}\n\n/* RepQuest additions */\n.footer{display:flex;flex-direction:column;align-items:center;gap:8px;text-align:center}\n.footer-credit{font-size:10px;color:#92929f;letter-spacing:.3px}\n.footer-credit a,.privacy-link{color:#ff7184;text-decoration:none}\n.footer-credit a{display:inline-flex;align-items:center;gap:5px;font-weight:800}\n.instagram-icon{width:14px;height:14px}\n.privacy-link{font-size:9px}\n.senpai-card{margin:18px 0 4px;padding:18px;display:flex;align-items:flex-start;gap:15px;border-color:#54303a}\n.senpai-avatar{width:48px;height:48px;flex:0 0 48px;display:grid;place-items:center;border-radius:12px;background:linear-gradient(145deg,#3b1420,#171018);border:1px solid #ff405b;color:#ff8192;font:900 17px 'Barlow Condensed',Impact,sans-serif}\n.senpai-copy{min-width:0}.senpai-copy h3{font:800 20px 'Barlow Condensed',Impact,sans-serif;letter-spacing:1px;margin:6px 0}.senpai-copy p,.senpai-copy small{display:block;color:#a0a0ad;font-size:11px;line-height:1.65;margin:0}.senpai-copy small{margin-top:8px;color:#777783;font-size:9px}\n.privacy-wrap{max-width:700px;margin:0 auto}.privacy-wrap h1{font:900 clamp(42px,9vw,68px)/.95 'Barlow Condensed',Impact,sans-serif;margin:15px 0}.privacy-intro{color:var(--muted);font-size:13px;line-height:1.7}.privacy-panel,.delete-panel{padding:20px;margin-top:16px}.privacy-panel h2,.delete-panel h2{font:800 19px 'Barlow Condensed',Impact,sans-serif;letter-spacing:.6px;margin:18px 0 6px}.privacy-panel h2:first-child{margin-top:0}.privacy-panel p{color:#a0a0ad;font-size:11px;line-height:1.75;margin:0}.delete-panel label{display:block;color:#c7c7d0;font-size:11px;font-weight:700;margin:12px 0 7px}.delete-panel input{width:100%;height:44px;border-radius:6px;border:1px solid #34343f;background:#0b0b10;color:#fff;padding:0 13px;font:13px Inter,system-ui,sans-serif}.button.danger{background:#541321;border-color:#a62a40;color:#fff}.privacy-signin{font-size:12px}.privacy-signin a{color:#ff7184}\n", 'js/app.js': '// Phase 1: install prompt and service-worker registration only.\n// No polling, analytics beacons or background network requests.\nif ("serviceWorker" in navigator) {\n  window.addEventListener("load", () => {\n    navigator.serviceWorker.register("/sw.js").catch((error) => {\n      console.warn("Service worker registration failed:", error);\n    });\n  });\n}\n', 'manifest.json': '{\n  "id": "/",\n  "name": "RepQuest",\n  "short_name": "RepQuest",\n  "description": "Track training, earn XP and level up with RepQuest.",\n  "start_url": "/",\n  "scope": "/",\n  "display": "standalone",\n  "orientation": "portrait",\n  "background_color": "#09090d",\n  "theme_color": "#09090d",\n  "icons": [\n    {\n      "src": "/static/icons/icon-192.svg",\n      "sizes": "192x192",\n      "type": "image/svg+xml",\n      "purpose": "any"\n    },\n    {\n      "src": "/static/icons/icon-512.svg",\n      "sizes": "512x512",\n      "type": "image/svg+xml",\n      "purpose": "any"\n    }\n  ]\n}\n', 'icons/icon-192.svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">\n<rect width="192" height="192" rx="38" fill="#09090d"/>\n<path d="M40 40h112v90l-56 28-56-28z" fill="#e51f40"/>\n<path d="M64 116V67h15l17 25 17-25h15v49h-17V94l-15 22-15-22v22z" fill="#fff"/>\n</svg>\n', 'icons/icon-512.svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">\n<rect width="512" height="512" rx="100" fill="#09090d"/>\n<path d="M105 105h302v245L256 425 105 350z" fill="#e51f40"/>\n<path d="M168 309V178h41l47 67 47-67h41v131h-46v-60l-42 60-42-60v60z" fill="#fff"/>\n</svg>\n'}
SERVICE_WORKER = 'const CACHE_NAME = "repquest-shell-v2";\nconst APP_SHELL = [\n  "/",\n  "/static/css/style.css",\n  "/static/js/app.js",\n  "/static/manifest.json",\n  "/static/icons/icon-192.svg",\n  "/static/icons/icon-512.svg"\n];\n\nself.addEventListener("install", (event) => {\n  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)));\n  self.skipWaiting();\n});\n\nself.addEventListener("activate", (event) => {\n  event.waitUntil(\n    caches.keys().then((keys) =>\n      Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key)))\n    )\n  );\n  self.clients.claim();\n});\n\n// Cache only the static app shell. Never cache authenticated pages or POST responses.\nself.addEventListener("fetch", (event) => {\n  const request = event.request;\n  const url = new URL(request.url);\n  if (request.method !== "GET" || url.origin !== self.location.origin) return;\n  if (url.pathname.startsWith("/static/")) {\n    event.respondWith(\n      caches.match(request).then((cached) =>\n        cached || fetch(request).then((response) => {\n          if (response.ok) {\n            const copy = response.clone();\n            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));\n          }\n          return response;\n        })\n      )\n    );\n  }\n});\n'

REQUIRED_TEMPLATES = (
    "base.html",
    "landing.html",
    "auth.html",
    "dashboard.html",
    "privacy.html",
    "error.html",
)
for _template_name in REQUIRED_TEMPLATES:
    if _template_name not in TEMPLATES:
        raise RuntimeError(f"Missing required embedded template: {_template_name}")

app = Flask(__name__, static_folder=None, template_folder=None)
template_loader = DictLoader(TEMPLATES)
app.jinja_loader = template_loader
app.jinja_env.loader = template_loader
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-this-before-deploying"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    WTF_CSRF_TIME_LIMIT=3600,
    MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)

csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "info"


class User(UserMixin):
    def __init__(self, user_id, username, email, created_at):
        self.id = str(user_id)
        self.username = username
        self.email = email
        self.created_at = created_at


@login_manager.user_loader
def load_user(user_id):
    row = get_db().execute(
        "SELECT id, username, email, created_at FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        return None
    return User(row["id"], row["username"], row["email"], row["created_at"])


@app.get("/static/<path:filename>")
def static(filename):
    # Serve only explicitly embedded assets; never expose arbitrary filesystem paths.
    content = STATIC_ASSETS.get(filename)
    if content is None:
        abort(404)
    content_type = guess_type(filename)[0] or "application/octet-stream"
    if filename.endswith(".svg"):
        content_type = "image/svg+xml"
    return Response(content, content_type=content_type + "; charset=utf-8" if content_type.startswith("text/") or content_type in ("application/javascript", "image/svg+xml") else content_type)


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
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if request.is_secure or app.config.get("SESSION_COOKIE_SECURE"):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    try:
        is_authenticated = current_user.is_authenticated
    except Exception:
        is_authenticated = False
    if is_authenticated:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


@app.teardown_appcontext
def teardown_db(exception=None):
    close_db()


@app.context_processor
def inject_year():
    return {"current_year": datetime.now(timezone.utc).year}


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
                cursor = db.execute(
                    "INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)",
                    (username, email, generate_password_hash(password)),
                )
                db.commit()
                login_user(User(cursor.lastrowid, username, email, None))
                flash("Account created. Your training journey starts here.", "success")
                return redirect(url_for("dashboard"))
            except Exception as exc:
                db.rollback()
                if "unique" in str(exc).lower():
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
            "SELECT id, username, email, password_hash, created_at FROM users WHERE lower(email) = ? OR lower(username) = ?",
            (identity, identity),
        ).fetchone()
        if row is None or not check_password_hash(row["password_hash"], password):
            flash("Incorrect username/email or password.", "error")
        else:
            login_user(User(row["id"], row["username"], row["email"], row["created_at"]))
            flash("Welcome back.", "success")
            return redirect(url_for("dashboard"))
    return render_template("auth.html", mode="login")


@app.post("/logout")
@login_required
def logout():
    logout_user()
    flash("You have signed out.", "info")
    return redirect(url_for("index"))


@app.get("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html")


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
        flash("Your RepQuest account has been deleted.", "success")
        return redirect(url_for("index"))
    return render_template("privacy.html")


@app.get("/health")
def health():
    return {"status": "ok"}, 200


def render_error_page(code, message):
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
    return render_error_page(400, "Your session expired or the form token was invalid. Please try again.")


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
