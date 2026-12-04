from datetime import date

import pytest

from inscript import mailbox
from inscript.core import Store
from test_workflow import mail


class Client:
    def __init__(self, sent=True, quoted=True):
        self.sent = sent
        self.quoted = quoted
        self.reads = 0

    def uid(self, cmd, *args):
        if cmd == 'search':
            return 'OK', [b'1 2']
        if 'BODY.PEEK' in args[-1]:
            self.reads += 1
            return 'OK', [(b'body', mail())]
        sent_label = rb'"\\Sent"' if self.quoted else rb'\Sent'
        return 'OK', [b'1 (X-GM-MSGID 123 X-GM-LABELS (' + (sent_label if self.sent else b'') + b') RFC822.SIZE 9999)']

    def logout(self):
        pass


@pytest.mark.parametrize('quoted', [True, False])
def test_imap_deduplicates_labels_and_peek(tmp_path, monkeypatch, quoted):
    from test_workflow import STAMP
    s = Store(tmp_path)
    client = Client(quoted=quoted)
    monkeypatch.setattr(mailbox, 'connect', lambda account: client)
    monkeypatch.setattr(mailbox, 'now', lambda: STAMP)
    monkeypatch.setattr('inscript.core.now', lambda: STAMP)
    assert mailbox.fetch(s) == 1
    assert client.reads == 1
    assert len(s.jobs()) == 1


def test_spoofed_sender_without_sent_label_is_ignored(tmp_path, monkeypatch):
    s = Store(tmp_path)
    client = Client(sent=False)
    monkeypatch.setattr(mailbox, 'connect', lambda account: client)
    assert mailbox.fetch(s) == 0
    assert client.reads == 0


def test_custom_label_does_not_count_as_sent():
    assert not mailbox.has_sent_label(rb'X-GM-LABELS ("My \\Sent label")')
    assert not mailbox.has_sent_label(rb'X-GM-LABELS (Sent)')


def test_unverified_live_flow_rejected(tmp_path):
    import json
    import pytest
    from inscript.publisher import read_flow, NeedsUser
    (tmp_path / 'instagram-flow.json').write_text(json.dumps({'verified_by_operator':False}))
    with pytest.raises(NeedsUser):
        read_flow(tmp_path, 'feed')
