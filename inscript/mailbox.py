"""Read-only Gmail IMAP; passwords remain in the operating system credential store."""
import imaplib
import re
import ssl
from datetime import timedelta

import keyring

from .core import Invalid, now

SERVICE = 'In Script / Gmail'


def has_sent_label(metadata):
    labels = re.search(rb'X-GM-LABELS \(((?:[^"()]|"(?:\\.|[^"\\])*")*)\)', metadata)
    if not labels:
        return False
    # Gmail uses either an IMAP atom or a quoted string with an escaped backslash.
    tokens = re.findall(rb'"(?:\\.|[^"\\])*"|[^ \t"]+', labels[1])
    return rb'\Sent' in tokens or rb'"\\Sent"' in tokens


def save_password(account, password):
    password = password.replace(' ', '')
    if not re.fullmatch('[a-zA-Z]{16}', password):
        raise Invalid('通常のGoogleパスワードではなく、16文字のアプリパスワードを入力してください。')
    keyring.set_password(SERVICE, account, password)


def configured(account):
    return bool(keyring.get_password(SERVICE, account))


def connect(account):
    password = keyring.get_password(SERVICE, account)
    if not password:
        raise Invalid('Gmailのアプリパスワードを接続設定で登録してください。')
    client = imaplib.IMAP4_SSL('imap.gmail.com', 993, ssl_context=ssl.create_default_context(), timeout=30)
    try:
        client.login(account, password)
        status, _ = client.select('INBOX', readonly=True)
        if status != 'OK':
            raise Invalid('Gmailの受信トレイを開けません。')
        return client
    except Exception:
        try:
            client.logout()
        except Exception:
            pass
        raise Invalid('Gmail接続に失敗しました。アプリパスワードとアカウントを確認してください。') from None


def fetch(store):
    """X-GM-MSGID is stable across Gmail labels; BODY.PEEK does not mark read."""
    account = store.settings()['gmail']
    client = connect(account)
    count = 0
    try:
        # Search ASCII headers broadly, then strictly validate decoded MIME headers.
        since = (now() - timedelta(days=1)).strftime('%d-%b-%Y')
        status, data = client.uid('search', None, 'SINCE', since, 'FROM', f'"{account}"', 'TO', f'"{account}"')
        if status != 'OK':
            raise Invalid('メール一覧を取得できません。')
        for uid in data[0].split():
            status, meta = client.uid('fetch', uid, '(X-GM-MSGID X-GM-LABELS RFC822.SIZE)')
            if status != 'OK':
                raise Invalid('メール情報を取得できません。')
            header = b' '.join(x for x in meta if isinstance(x, bytes))
            match = re.search(rb'X-GM-MSGID (\d+)', header)
            size = re.search(rb'RFC822.SIZE (\d+)', header)
            # This workflow sends to self. Gmail's server-side Sent label prevents
            # an external message with a forged From header from being published.
            if not has_sent_label(header):
                continue
            if not match or not size or int(size[1]) > 25 * 1024 * 1024:
                continue
            message_id = 'gmail:' + match[1].decode()
            with store.db() as db:
                if db.execute('SELECT 1 FROM messages WHERE message_id=?', (message_id,)).fetchone():
                    continue
            status, content = client.uid('fetch', uid, '(BODY.PEEK[])')
            if status != 'OK':
                raise Invalid('メール本文を取得できません。')
            raw = next((x[1] for x in content if isinstance(x, tuple)), None)
            if not raw:
                continue
            from email import policy
            from email.parser import BytesParser
            msg = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
            if str(msg.get('Subject', '')) != '【本日の投稿】':
                continue
            try:
                _, state = store.ingest(raw, message_id)
                count += state == 'new'
            except Invalid as exc:
                store.event(str(exc), level='error')
                # Remember rejected immutable Gmail messages to avoid alert flooding.
                with store.db() as db:
                    db.execute('INSERT OR IGNORE INTO messages VALUES(?,?,NULL)', (message_id, 'rejected'))
        store.runtime('gmail_status', '接続済み')
        store.runtime('last_mail_check', now().isoformat())
        return count
    finally:
        try:
            client.logout()
        except Exception:
            pass
