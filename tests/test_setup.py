import pytest
from werkzeug.security import check_password_hash

from inscript.__main__ import setup_password


def test_setup_retries_and_accepts_five_characters(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr('inscript.__main__.sys.version_info', (3, 14))
    replies = iter(('four', 'first', 'wrong', 'abcde', 'abcde'))
    prompts = []

    def enter(prompt, *, echo_char):
        prompts.append(prompt)
        assert echo_char == '*'
        return next(replies)

    monkeypatch.setattr('inscript.__main__.getpass.getpass', enter)
    setup_password(tmp_path)

    assert len(prompts) == 5
    assert check_password_hash((tmp_path / 'admin.hash').read_text(), 'abcde')
    output = capsys.readouterr().out
    assert '5文字以上で入力してください' in output
    assert '一致しません' in output
    assert 'abcde' not in output


def test_cancelling_setup_preserves_admin_hash(tmp_path, monkeypatch):
    admin_hash = tmp_path / 'admin.hash'
    admin_hash.write_text('previous hash')

    def cancel(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr('inscript.__main__.getpass.getpass', cancel)
    with pytest.raises(SystemExit, match='中断しました'):
        setup_password(tmp_path)

    assert admin_hash.read_text() == 'previous hash'
