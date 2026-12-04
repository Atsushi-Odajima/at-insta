import hashlib
import hmac
import json
import os
import secrets
import socket
import time
from datetime import timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, session, url_for
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash

from . import mailbox, publisher
from .core import DEFAULTS, Invalid, Store, image_check, now
from .engine import Engine

LABELS = dict(pending='投稿待ち', running='実行中', success='公開済み', simulated='模擬投稿済み',
              unknown='結果不明', needs_user='手動対応待ち', failed='失敗', cancelled='キャンセル')


class InScriptSession(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        return request.is_secure or super().get_cookie_secure(app)


def create_app(root=None, testing=False):
    root = Path(root or os.environ.get('INSCRIPT_DATA', 'data')).resolve()
    store = Store(root)
    secret = root / 'session.key'
    if not secret.exists():
        secret.write_text(secrets.token_hex(32), encoding='ascii')
    app = Flask(__name__)
    app.session_interface = InScriptSession()
    app.config.update(SECRET_KEY=secret.read_text(), MAX_CONTENT_LENGTH=25*1024*1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                      SESSION_COOKIE_SECURE=os.environ.get('INSCRIPT_HTTPS') == '1',
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12), TESTING=testing)
    engine = Engine(store)
    app.extensions.update(store=store, engine=engine)
    attempts = {}

    @app.before_request
    def protect():
        if request.endpoint in ('static', 'health'):
            return
        if request.endpoint != 'login' and not session.get('authenticated'):
            if request.path.startswith('/api/'):
                return jsonify(error='ログインしてください。'), 401
            return redirect(url_for('login'))
        if request.method == 'POST':
            token = request.headers.get('X-CSRF-Token') or request.form.get('csrf', '')
            if not hmac.compare_digest(token, session.get('csrf', 'invalid')):
                abort(403)

    @app.after_request
    def headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        return response

    @app.errorhandler(Invalid)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(413)
    def too_large(exc):
        return jsonify(error='ファイルサイズが上限を超えています。'), 413

    @app.get('/health')
    def health():
        return 'In Script', 200, {'Content-Type': 'text/plain; charset=utf-8'}

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        session.setdefault('csrf', secrets.token_hex(24))
        error = None
        if request.method == 'POST':
            addr = request.remote_addr
            failures = [t for t in attempts.get(addr, []) if time.monotonic()-t < 300]
            authfile = root / 'admin.hash'
            if len(failures) >= 8:
                error = 'しばらく待ってから再度ログインしてください。'
            elif authfile.exists() and check_password_hash(authfile.read_text(), request.form.get('password', '')):
                session.clear()
                session.update(authenticated=True, csrf=secrets.token_hex(24))
                session.permanent = True
                attempts.pop(addr, None)
                return redirect('/')
            else:
                failures.append(time.monotonic())
                attempts[addr] = failures
                error = 'パスワードが違うか、初回セットアップが完了していません。'
        return render_template('login.html', error=error)

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect('/login')

    @app.get('/')
    def index():
        return render_template('index.html')

    @app.get('/api/state')
    def state():
        s = store.settings()
        with store.db() as db:
            events = [dict(r) for r in db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 60')]
        try:
            gmail_ready = mailbox.configured(s['gmail'])
        except Exception:
            gmail_ready = False
        jobs = store.jobs()
        for job in jobs:
            job['approval_needed'] = s['review'] and not job['approved']
        return jsonify(settings=s, jobs=jobs, events=events, labels=LABELS, today=now().date().isoformat(),
                       pc=socket.gethostname(), heartbeat=store.runtime('heartbeat'),
                       gmail_ready=gmail_ready, gmail_status=store.runtime('gmail_status'),
                       last_check=store.runtime('last_mail_check'),
                       instagram_status=store.runtime('instagram_status') or '未確認',
                       flow_ready=(root / 'instagram-flow.json').exists())

    @app.post('/api/settings')
    def settings():
        value = request.get_json()
        if not isinstance(value, dict):
            raise Invalid('設定が不正です。')
        with engine.exclusive():
            s = store.settings()
            for key in ('auto', 'review'):
                if key in value:
                    if type(value[key]) is not bool:
                        raise Invalid('設定が不正です。')
                    s[key] = value[key]
            for key in ('start', 'end'):
                if key in value:
                    import re
                    if not isinstance(value[key], str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value[key]):
                        raise Invalid('時刻をHH:MMで入力してください。')
                    s[key] = value[key]
            if s['start'] >= s['end']:
                raise Invalid('待機期限は開始時刻より後にしてください（日付またぎ不可）。')
            if 'interval' in value:
                if type(value['interval']) is not int or not 30 <= value['interval'] <= 3600:
                    raise Invalid('確認間隔は30〜3600秒です。')
                s['interval'] = value['interval']
            if 'weekdays' in value:
                days = value['weekdays']
                if not isinstance(days, list) or not days or any(type(d) is not int or d not in range(7) for d in days):
                    raise Invalid('対象曜日を選択してください。')
                s['weekdays'] = sorted(set(days))
            if 'mode' in value:
                if value['mode'] not in ('test', 'live'):
                    raise Invalid('実行モードが不正です。')
                if value['mode'] == 'live' and s['mode'] != 'live':
                    if value.get('confirmation') != '本番投稿を有効にする':
                        raise Invalid('本番切り替えの確認文が必要です。')
                    try:
                        publisher.read_flow(root, 'feed')
                        publisher.read_flow(root, 'story')
                    except publisher.NeedsUser as exc:
                        raise Invalid(str(exc)) from None
                if value['mode'] != s['mode']:
                    s['auto'] = False
                s['mode'] = value['mode']
            store.save_settings(s)
        store.event('設定を更新しました。公開処理中の取り消しは保証されません。')
        return jsonify(ok=True)

    @app.post('/api/import')
    def import_mail():
        file = request.files.get('mail')
        if not file:
            raise Invalid('EMLファイルを選択してください。')
        raw = file.read()
        with engine.exclusive():
            job_id, status = store.ingest(raw, 'eml:' + hashlib.sha256(raw).hexdigest())
        return jsonify(ok=True, id=job_id, status=status)

    @app.post('/api/fetch')
    def fetch_mail():
        count = engine.fetch()
        body = request.get_json(silent=True) or {}
        if body.get('publish'):
            for job in store.jobs():
                if job['day'] == now().date().isoformat() and not job['conflict']:
                    if store.settings()['review'] and not job['approved']:
                        continue
                    engine.publish(job['id'], manual=True)
        return jsonify(ok=True, count=count)

    @app.post('/api/gmail')
    def gmail():
        value = request.get_json() or {}
        with engine.exclusive():
            try:
                mailbox.save_password(store.settings()['gmail'], value.get('password', ''))
            except Invalid:
                raise
            except Exception:
                raise Invalid('OSの資格情報ストアへ保存できません。Windowsで実行してください。') from None
        return jsonify(ok=True)

    @app.get('/assets/<int:job_id>/<kind>')
    def asset(job_id, kind):
        if kind not in ('feed', 'story'):
            abort(404)
        job = store.job(job_id)
        return send_file(root / 'assets' / job[kind + '_path'], mimetype='image/png')

    @app.post('/api/jobs/<int:job_id>/edit')
    def edit(job_id):
        with engine.exclusive():
            job = store.job(job_id)
            if any(job[k + '_state'] not in ('pending', 'simulated') for k in ('feed', 'story')):
                raise Invalid('公開処理済み・結果不明の素材は変更できません。')
            caption = request.form.get('caption', '')
            if not caption.strip() or len(caption) > 2200:
                raise Invalid('文章は1〜2200文字にしてください。')
            paths = {kind: job[kind + '_path'] for kind in ('feed', 'story')}
            for kind in ('feed', 'story'):
                file = request.files.get(kind)
                if file and file.filename:
                    data = file.read()
                    image_check(data, kind)
                    paths[kind] = hashlib.sha256(data).hexdigest() + '.png'
                    (root / 'assets' / paths[kind]).write_bytes(data)
            with store.db() as db:
                db.execute('UPDATE jobs SET caption=?,feed_path=?,story_path=?,approved=0 WHERE id=?',
                           (caption, paths['feed'], paths['story'], job_id))
            store.event('素材を編集しました。必要に応じて再承認してください。', job_id)
        return jsonify(ok=True)

    @app.post('/api/jobs/<int:job_id>/<action>')
    def action(job_id, action):
        if action == 'publish':
            engine.publish(job_id, manual=True)
            return jsonify(ok=True)
        with engine.exclusive():
            job = store.job(job_id)
            body = request.get_json(silent=True) or {}
            with store.db() as db:
                if action == 'approve':
                    if job['conflict']:
                        raise Invalid('先に競合を解決してください。')
                    db.execute('UPDATE jobs SET approved=1 WHERE id=?', (job_id,))
                elif action == 'keep':
                    db.execute('UPDATE jobs SET conflict=0,approved=0 WHERE id=?', (job_id,))
                elif action == 'cancel':
                    for kind in ('feed', 'story'):
                        if job[kind+'_state'] in ('pending', 'needs_user', 'simulated'):
                            db.execute(f"UPDATE jobs SET {kind}_state='cancelled' WHERE id=?", (job_id,))
                elif action == 'resolve':
                    kind, result = body.get('kind'), body.get('result')
                    if kind not in ('feed', 'story') or result not in ('published', 'not_published'):
                        raise Invalid('確認結果が不正です。')
                    if job[kind+'_state'] not in ('unknown', 'needs_user', 'simulated', 'cancelled'):
                        raise Invalid('この投稿は再開対象ではありません。')
                    if body.get('confirmed') is not True:
                        raise Invalid('Instagramの公開状況を確認してください。')
                    target = 'success' if result == 'published' else 'pending'
                    db.execute(f'UPDATE jobs SET {kind}_state=? WHERE id=?', (target, job_id))
                else:
                    abort(404)
            store.event(f'手動操作：{action}', job_id)
        return jsonify(ok=True)

    return app
