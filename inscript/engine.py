import threading
import time
from contextlib import contextmanager

import portalocker

from . import mailbox, publisher
from .core import Invalid, in_window, now


class Engine:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None

    @contextmanager
    def exclusive(self):
        # Serializes UI changes, ingestion, publishing and the separate worker process.
        with self.lock:
            try:
                with portalocker.Lock(str(self.store.root / 'operations.lock'), timeout=1):
                    yield
            except portalocker.exceptions.LockException:
                raise Invalid('別の処理が実行中です。完了後に再度操作してください。') from None

    def recover(self):
        with self.exclusive():
            self.store.recover()

    def fetch(self):
        with self.exclusive():
            try:
                return mailbox.fetch(self.store)
            except Exception as exc:
                message = str(exc) if isinstance(exc, Invalid) else 'Gmail取得に失敗しました。接続を確認してください。'
                self.store.runtime('gmail_status', message)
                self.store.event(message, level='error')
                raise Invalid(message) from None

    def publish(self, job_id, manual=False, stamp=None):
        fixed_stamp = stamp
        stamp = stamp or now()
        with self.exclusive():
            s = self.store.settings()
            job = self.store.job(job_id)
            if job['day'] != stamp.date().isoformat():
                raise Invalid('当日以外の素材は投稿できません。')
            if job['conflict']:
                raise Invalid('内容の競合を解決してください。')
            if s['review'] and not job['approved']:
                raise Invalid('投稿前確認がONです。先に内容を承認してください。')
            if not manual and (not s['auto'] or not in_window(s, stamp)):
                return
            for kind in ('feed', 'story'):
                job = self.store.job(job_id)
                # Test results must not become live posts merely by changing the mode.
                if job[kind + '_state'] != 'pending':
                    continue
                s = self.store.settings()
                if not manual and (not s['auto'] or not in_window(s, fixed_stamp or now())):
                    return
                if s['mode'] == 'test':
                    self.store.state(job_id, kind, 'simulated')
                    self.store.event(f'{kind}：模擬投稿が完了しました（Instagramには未公開）。', job_id)
                    continue
                submitted = False
                def before_submit():
                    nonlocal submitted
                    if not manual and not in_window(self.store.settings(), fixed_stamp or now()):
                        raise Invalid('操作中に投稿時間枠を終了しました。')
                    # State commits before an irreversible remote action.
                    self.store.state(job_id, kind, 'running')
                    submitted = True
                try:
                    publisher.publish(self.store, job, kind, before_submit)
                    self.store.state(job_id, kind, 'success')
                    self.store.event(f'{kind}：公開完了表示を確認しました。', job_id)
                except Exception:
                    state = 'unknown' if submitted else 'needs_user'
                    self.store.state(job_id, kind, state)
                    self.store.event('公開結果が不明です。再投稿前にInstagramで確認してください。' if submitted
                                     else '本番操作を完了できません。ログイン状態と操作設定を確認してください。', job_id, 'error')
                    break

    def process_pending(self, stamp=None):
        stamp = stamp or now()
        s = self.store.settings()
        if not s['auto'] or not in_window(s, stamp):
            return
        for job in self.store.jobs():
            if job['day'] == stamp.date().isoformat() and not job['conflict'] and (not s['review'] or job['approved']):
                self.publish(job['id'], stamp=stamp)

    def loop(self):
        last_fetch = 0
        while not self.stop_event.is_set():
            self.store.runtime('heartbeat', now().isoformat())
            try:
                s, stamp = self.store.settings(), now()
                if s['auto'] and in_window(s, stamp):
                    if time.monotonic() - last_fetch >= s['interval']:
                        last_fetch = time.monotonic()
                        self.fetch()
                    self.process_pending()
                elif s['auto'] and stamp.weekday() in s['weekdays'] and stamp.strftime('%H:%M') > s['end']:
                    key = 'deadline:' + stamp.date().isoformat()
                    if not self.store.runtime(key):
                        self.store.event('本日の待機期限を終了しました。未着・未処理の投稿は翌日に自動実行しません。')
                        self.store.runtime(key, 'done')
            except Invalid:
                pass
            except Exception:
                self.store.event('定期処理でエラーが発生しました。接続状態を確認してください。', level='error')
            self.stop_event.wait(5)

    def start(self):
        self.recover()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()
