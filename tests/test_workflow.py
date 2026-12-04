import io
import json
from datetime import date, datetime
from email.message import EmailMessage

import pytest
from PIL import Image
from werkzeug.security import generate_password_hash

from inscript.core import ACCOUNT, JST, Invalid, Store, in_window, parse_mail
from inscript.engine import Engine
from inscript.web import create_app

DAY = date(2026, 12, 4)
STAMP = datetime(2026, 12, 4, 20, 0, tzinfo=JST)


def png(kind):
    b = io.BytesIO()
    Image.new('RGB', (400, 500) if kind == 'feed' else (360, 640)).save(b, 'PNG')
    return b.getvalue()


def mail(caption='今日のご案内', day=DAY, html=False, missing=False, duplicate=False):
    msg = EmailMessage()
    msg['From'] = msg['To'] = ACCOUNT
    msg['Subject'] = '【本日の投稿】'
    obj = dict(schema_version=1, content_id=f'ig-daily-{day}', publication_date=str(day),
               timezone='Asia/Tokyo', feed=dict(image_filename=f'feed_{day}.png', caption=caption),
               story=dict(image_filename=f'story_{day}.png'))
    text = json.dumps(obj, ensure_ascii=False)
    msg.set_content('<div>'+text+'</div>' if html else text, subtype='html' if html else 'plain')
    for kind in (['feed'] if missing else ['feed', 'story']):
        msg.add_attachment(png(kind), maintype='image', subtype='png', filename=f'{kind}_{day}.png')
    if duplicate:
        msg.add_attachment(png('feed'), maintype='image', subtype='png', filename=f'feed_{day}.png')
    return msg.as_bytes()


@pytest.mark.parametrize('html', [False, True])
def test_mime(html):
    obj, images, digest = parse_mail(mail(html=html), DAY)
    assert obj['feed']['caption'] == '今日のご案内'
    assert len(images) == 2


@pytest.mark.parametrize('kwargs', [dict(missing=True), dict(duplicate=True), dict(caption=''), dict(day=date(2026,12,3))])
def test_reject_bad_mail(kwargs):
    with pytest.raises(Invalid):
        parse_mail(mail(**kwargs), DAY)


def test_reject_sender_and_subject():
    raw = mail().replace(ACCOUNT.encode(), b'other@example.com')
    with pytest.raises(Invalid):
        parse_mail(raw, DAY)


def test_dedup_and_conflict(tmp_path):
    s = Store(tmp_path)
    jid, _ = s.ingest(mail(), 'gmail:1', DAY)
    assert s.ingest(mail(), 'gmail:1', DAY)[1] == 'duplicate'
    assert s.ingest(mail(), 'gmail:2', DAY)[1] == 'duplicate'
    assert len(s.jobs()) == 1
    assert s.ingest(mail(caption='変更'), 'gmail:3', DAY)[1] == 'conflict'
    assert s.job(jid)['conflict'] == 1
    assert s.job(jid)['caption'] == '今日のご案内'


def test_review_and_simulation(tmp_path):
    s = Store(tmp_path)
    jid, _ = s.ingest(mail(), 'gmail:1', DAY)
    config = s.settings()
    config.update(review=True, auto=True)
    s.save_settings(config)
    e = Engine(s)
    e.process_pending(STAMP)
    assert s.job(jid)['feed_state'] == 'pending'
    with s.db() as db:
        db.execute('UPDATE jobs SET approved=1')
    e.process_pending(STAMP)
    assert s.job(jid)['feed_state'] == 'simulated'
    e.process_pending(STAMP)
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM events WHERE text LIKE '%模擬投稿%'").fetchone()[0] == 2


def test_schedule_and_stale(tmp_path):
    s = Store(tmp_path)
    settings = s.settings()
    assert in_window(settings, STAMP)
    assert not in_window(settings, STAMP.replace(hour=19, minute=0))
    assert not in_window(settings, STAMP.replace(hour=23, minute=59))
    assert not in_window(settings, STAMP.replace(day=6))
    jid, _ = s.ingest(mail(), 'm', DAY)
    with pytest.raises(Invalid):
        Engine(s).publish(jid, manual=True, stamp=STAMP.replace(day=5))


def test_partial_success_unknown_and_recovery(tmp_path, monkeypatch):
    s = Store(tmp_path)
    jid, _ = s.ingest(mail(), 'm', DAY)
    conf = s.settings(); conf['mode'] = 'live'; s.save_settings(conf)
    calls = []
    def publish(store, job, kind, before):
        calls.append(kind)
        before()
        if kind == 'story':
            raise ConnectionError()
    monkeypatch.setattr('inscript.publisher.publish', publish)
    e = Engine(s)
    e.publish(jid, True, STAMP)
    assert s.job(jid)['feed_state'] == 'success'
    assert s.job(jid)['story_state'] == 'unknown'
    e.publish(jid, True, STAMP)
    assert calls == ['feed', 'story']
    s.state(jid, 'story', 'running')
    Store(tmp_path).recover()
    assert s.job(jid)['story_state'] == 'unknown'


def test_no_flow_never_publishes(tmp_path):
    s = Store(tmp_path)
    jid, _ = s.ingest(mail(), 'm', DAY)
    conf = s.settings(); conf['mode'] = 'live'; s.save_settings(conf)
    Engine(s).publish(jid, True, STAMP)
    assert s.job(jid)['feed_state'] == 'needs_user'
    assert s.job(jid)['story_state'] == 'pending'


def test_concurrent_ingest(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    s = Store(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda i: s.ingest(mail(), f'm:{i}', DAY), range(8)))
    assert len(s.jobs()) == 1
    assert sum(state == 'new' for _, state in results) == 1


def test_web_auth_csrf_settings(tmp_path):
    app = create_app(tmp_path, testing=True)
    (tmp_path / 'admin.hash').write_text(generate_password_hash('a-strong-test-password'))
    client = app.test_client()
    assert client.get('/api/state').status_code == 401
    client.get('/login')
    with client.session_transaction() as sess:
        csrf = sess['csrf']
    assert client.post('/login', data={'csrf':csrf, 'password':'a-strong-test-password'}).status_code == 302
    assert client.post('/api/settings', json={'auto':True}).status_code == 403
    with client.session_transaction() as sess:
        csrf = sess['csrf']
    hdr = {'X-CSRF-Token':csrf}
    assert client.post('/api/settings', json={'auto':True}, headers=hdr).status_code == 200
    assert client.post('/api/settings', json={'start':'25:00'}, headers=hdr).status_code == 400
    assert client.post('/api/settings', json={'mode':'live','confirmation':'本番投稿を有効にする'}, headers=hdr).status_code == 400
    data = client.get('/api/state').json
    assert data['settings']['auto'] is True
    assert data['settings']['mode'] == 'test'


def test_image_payload_and_json_types():
    from inscript.core import image_check, unique_object
    with pytest.raises(Invalid):
        image_check(b'not an image', 'feed')
    with pytest.raises(Invalid):
        image_check(png('feed'), 'story')
    with pytest.raises(Invalid):
        unique_object([('a',1),('a',2)])
