import hashlib
import io
import json
import re
import sqlite3
import warnings
from contextlib import contextmanager
from datetime import datetime, date
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

JST = ZoneInfo('Asia/Tokyo')
ACCOUNT = 'kurodakuro.2025@gmail.com'
DEFAULTS = dict(auto=False, review=False, start='19:30', end='23:30', interval=120,
                weekdays=[0, 1, 2, 3, 4, 5], mode='test', gmail=ACCOUNT)


def now():
    return datetime.now(JST)


class Invalid(ValueError):
    pass


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag in ('br', 'p', 'div'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def image_check(data, kind):
    if not data or len(data) > 8 * 1024 * 1024:
        raise Invalid('画像は8MB以下のPNGにしてください。')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                if im.format != 'PNG':
                    raise Invalid('添付の実体がPNGではありません。')
                w, h = im.size
                if not (320 <= w <= 2160 and 320 <= h <= 3840):
                    raise Invalid('画像は幅320〜2160、高さ320〜3840pxにしてください。')
                ratio = w / h
                if kind == 'story' and abs(ratio - 9/16) > .015:
                    raise Invalid('ストーリー画像は9:16にしてください。')
                if kind == 'feed' and not .8 <= ratio <= 1.91:
                    raise Invalid('通常投稿画像は4:5〜1.91:1にしてください。')
                im.verify()
    except Invalid:
        raise
    except Exception:
        raise Invalid('PNG画像を読み取れません。') from None


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid('JSONに同じキーが複数あります。')
        result[key] = value
    return result


def parse_mail(raw, today, account=ACCOUNT):
    if len(raw) > 25 * 1024 * 1024:
        raise Invalid('メールが25MBを超えています。')
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    if len(msg.get_all('From', [])) != 1 or len(msg.get_all('Subject', [])) != 1:
        raise Invalid('メールヘッダーが不正です。')
    senders = [v.lower() for _, v in getaddresses(msg.get_all('From', []))]
    recipients = [v.lower() for _, v in getaddresses(msg.get_all('To', []))]
    if senders != [account.lower()] or account.lower() not in recipients:
        raise Invalid('送信元または宛先が指定アカウントと一致しません。')
    if str(msg.get('Subject', '')) != '【本日の投稿】':
        raise Invalid('件名が一致しません。')
    body = msg.get_body(preferencelist=('plain', 'html'))
    if body is None:
        raise Invalid('本文がありません。')
    text = body.get_content()
    if body.get_content_subtype() == 'html':
        parser = TextOnly()
        parser.feed(text)
        text = ''.join(parser.parts)
    try:
        obj = json.loads(text, object_pairs_hook=unique_object)
    except (ValueError, TypeError):
        raise Invalid('本文をJSONとして解析できません。') from None
    if not isinstance(obj, dict) or type(obj.get('schema_version')) is not int or obj['schema_version'] != 1:
        raise Invalid('schema_versionは整数1が必要です。')
    day = obj.get('publication_date')
    if not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise Invalid('日付の形式が不正です。')
    try:
        date.fromisoformat(day)
    except ValueError:
        raise Invalid('存在しない日付です。') from None
    if day != today.isoformat():
        raise Invalid('対象日が本日ではありません。過去の素材は投稿しません。')
    if obj.get('timezone') != 'Asia/Tokyo' or obj.get('content_id') != f'ig-daily-{day}':
        raise Invalid('タイムゾーンまたはcontent_idが不正です。')
    images = {}
    for part in msg.walk():
        name = part.get_filename()
        if name:
            if name in images:
                raise Invalid('同名の添付ファイルが複数あります。')
            images[name] = part.get_payload(decode=True)
    for kind in ('feed', 'story'):
        entry = obj.get(kind)
        expected = f'{kind}_{day}.png'
        if not isinstance(entry, dict) or entry.get('image_filename') != expected or expected not in images:
            raise Invalid(f'{kind}の添付画像が不足、またはファイル名が不正です。')
        image_check(images[expected], kind)
    caption = obj['feed'].get('caption')
    if not isinstance(caption, str) or not caption.strip() or len(caption) > 2200:
        raise Invalid('キャプションは1〜2200文字で指定してください。')
    selected = {kind: images[obj[kind]['image_filename']] for kind in ('feed', 'story')}
    digest = hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode())
    for kind in ('feed', 'story'):
        digest.update(selected[kind])
    return obj, selected, digest.hexdigest()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / 'assets').mkdir(exist_ok=True)
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY, content_id TEXT UNIQUE NOT NULL, day TEXT NOT NULL,
                digest TEXT NOT NULL, caption TEXT NOT NULL, created TEXT NOT NULL,
                approved INTEGER NOT NULL DEFAULT 0, conflict INTEGER NOT NULL DEFAULT 0,
                feed_state TEXT NOT NULL DEFAULT 'pending', story_state TEXT NOT NULL DEFAULT 'pending',
                feed_path TEXT NOT NULL, story_path TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS messages (message_id TEXT PRIMARY KEY, digest TEXT NOT NULL, job_id INTEGER);
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, job_id INTEGER, level TEXT, text TEXT);
            CREATE TABLE IF NOT EXISTS runtime (key TEXT PRIMARY KEY, value TEXT);
            ''')
            db.execute('INSERT OR IGNORE INTO settings VALUES(1,?)', (json.dumps(DEFAULTS),))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / 'inscript.db', timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def settings(self):
        with self.db() as db:
            return json.loads(db.execute('SELECT value FROM settings WHERE id=1').fetchone()[0])

    def save_settings(self, value):
        with self.db() as db:
            db.execute('UPDATE settings SET value=? WHERE id=1', (json.dumps(value),))

    def event(self, text, job_id=None, level='info'):
        with self.db() as db:
            db.execute('INSERT INTO events(time,job_id,level,text) VALUES(?,?,?,?)', (now().isoformat(), job_id, level, text))

    def runtime(self, key, value=None):
        with self.db() as db:
            if value is not None:
                db.execute('INSERT OR REPLACE INTO runtime VALUES(?,?)', (key, str(value)))
            row = db.execute('SELECT value FROM runtime WHERE key=?', (key,)).fetchone()
            return row[0] if row else ''

    def jobs(self):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT * FROM jobs ORDER BY id DESC')]

    def job(self, job_id):
        with self.db() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise Invalid('投稿が見つかりません。')
            return dict(row)

    def ingest(self, raw, message_id, today=None):
        obj, images, digest = parse_mail(raw, today or now().date(), self.settings()['gmail'])
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT * FROM messages WHERE message_id=?', (message_id,)).fetchone()
            if prior and prior['digest'] == digest:
                return prior['job_id'], 'duplicate'
            old = db.execute('SELECT * FROM jobs WHERE content_id=?', (obj['content_id'],)).fetchone()
            if old:
                if old['digest'] != digest:
                    db.execute('UPDATE jobs SET conflict=1, approved=0 WHERE id=?', (old['id'],))
                    state = 'conflict'
                else:
                    state = 'duplicate'
                db.execute('INSERT OR IGNORE INTO messages VALUES(?,?,?)', (message_id, digest, old['id']))
                job_id = old['id']
            else:
                paths = {}
                for kind, data in images.items():
                    name = hashlib.sha256(data).hexdigest() + '.png'
                    (self.root / 'assets' / name).write_bytes(data)
                    paths[kind] = name
                cursor = db.execute('''INSERT INTO jobs(content_id,day,digest,caption,created,feed_path,story_path)
                    VALUES(?,?,?,?,?,?,?)''', (obj['content_id'], obj['publication_date'], digest,
                    obj['feed']['caption'], now().isoformat(), paths['feed'], paths['story']))
                job_id, state = cursor.lastrowid, 'new'
                db.execute('INSERT INTO messages VALUES(?,?,?)', (message_id, digest, job_id))
        self.event({'new':'素材メールを取り込みました。', 'duplicate':'取り込み済みのメールです。',
                    'conflict':'同じcontent_idに異なる内容があります。既存内容を確認してください。'}[state], job_id)
        return job_id, state

    def state(self, job_id, kind, value):
        if kind not in ('feed', 'story'):
            raise Invalid('投稿形式が不正です。')
        with self.db() as db:
            db.execute(f'UPDATE jobs SET {kind}_state=? WHERE id=?', (value, job_id))

    def recover(self):
        with self.db() as db:
            for kind in ('feed', 'story'):
                db.execute(f"UPDATE jobs SET {kind}_state='unknown' WHERE {kind}_state='running'")


def in_window(settings, stamp):
    return stamp.weekday() in settings['weekdays'] and settings['start'] <= stamp.strftime('%H:%M') <= settings['end']
