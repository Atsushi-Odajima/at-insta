import argparse
import _thread
import getpass
import io
import json
import os
import socket
import sys
import threading
from email.message import EmailMessage
from pathlib import Path

import portalocker
from PIL import Image, ImageDraw
from werkzeug.security import generate_password_hash

from .core import ACCOUNT, Store, now

MIN_ADMIN_PASSWORD_LENGTH = 5


def setup_password(root):
    print(f'In Script / 管理パスワードの設定（{MIN_ADMIN_PASSWORD_LENGTH}文字以上）')
    masked_input = sys.version_info >= (3, 14)
    if masked_input:
        print('入力した文字は * で表示されます。入力後に Enter を押してください。')
    else:
        print('入力中は画面に何も表示されません。そのまま入力して Enter を押してください。')
    options = {'echo_char': '*'} if masked_input else {}

    try:
        while True:
            password = getpass.getpass('パスワード: ', **options)
            if len(password) < MIN_ADMIN_PASSWORD_LENGTH:
                print(f'{MIN_ADMIN_PASSWORD_LENGTH}文字以上で入力してください。')
                continue
            confirmation = getpass.getpass('確認（同じパスワード）: ', **options)
            if password == confirmation:
                break
            print('確認の入力が一致しません。もう一度入力してください。')
    except (KeyboardInterrupt, EOFError):
        raise SystemExit('\nパスワード設定を中断しました。') from None

    (root / 'admin.hash').write_text(generate_password_hash(password), encoding='ascii')
    print('設定しました。次は「起動.cmd」を実行してください。')


def main():
    parser = argparse.ArgumentParser(description='In Script')
    parser.add_argument('command', choices=['setup', 'serve', 'sample', 'instagram-login', 'desktop', 'private-setup'])
    parser.add_argument('--data', default=os.environ.get('INSCRIPT_DATA', 'data'))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--private-proxy', action='store_true')
    parser.add_argument('--managed', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = Path(args.data).resolve()
    if args.command == 'desktop':
        from .desktop import run
        run(root)
        return
    if args.command == 'private-setup':
        from .private_access import setup_private_access
        setup_private_access()
        input('Enterを押すと設定ウィンドウを閉じます。')
        return
    store = Store(root)
    if args.command == 'setup':
        setup_password(root)
    elif args.command == 'serve':
        if not (root / 'admin.hash').exists():
            raise SystemExit('先にセットアップ.cmdを実行してください。')
        from .web import create_app
        from waitress import create_server
        proxy = {}
        if args.private_proxy:
            if args.host != '127.0.0.1':
                parser.error('--private-proxy requires --host 127.0.0.1')
            proxy = dict(trusted_proxy='127.0.0.1', trusted_proxy_headers={'x-forwarded-proto'})
        # One server/worker per data directory; guard startup recovery as well.
        with portalocker.Lock(str(root / 'server.lock'), timeout=1):
            app = create_app(root)
            server = create_server(app, host=args.host, port=args.port, threads=6, asyncore_loop_timeout=1, **proxy)
            engine = app.extensions['engine']
            engine.start()
            print(f'In Script: http://127.0.0.1:{args.port}')
            if args.host == '0.0.0.0':
                print('LAN公開モードです。信頼できるネットワークのみで使用してください。')
            if args.managed:
                def stop_when_desktop_exits():
                    sys.stdin.buffer.read(1)
                    engine.stop_event.set()
                    _thread.interrupt_main()

                threading.Thread(target=stop_when_desktop_exits, daemon=True).start()
            try:
                server.run()
            finally:
                server.close()
                engine.stop_event.set()
                engine.thread.join(timeout=10)
    elif args.command == 'sample':
        day = now().date().isoformat()
        msg = EmailMessage()
        msg['From'] = msg['To'] = ACCOUNT
        msg['Subject'] = '【本日の投稿】'
        obj = dict(schema_version=1, content_id=f'ig-daily-{day}', publication_date=day,
                   timezone='Asia/Tokyo', feed=dict(image_filename=f'feed_{day}.png', caption='In Script 動作確認用のサンプルです。実際の営業案内ではありません。'),
                   story=dict(image_filename=f'story_{day}.png'))
        msg.set_content(json.dumps(obj, ensure_ascii=False))
        for kind, size in [('feed', (1080, 1350)), ('story', (1080, 1920))]:
            im = Image.new('RGB', size, '#fff7f1')
            draw = ImageDraw.Draw(im)
            draw.rectangle((60, 60, 1020, size[1]-60), outline='#ed651f', width=8)
            draw.text((120, 180), 'In Script', fill='#202020', font_size=100)
            draw.text((120, 340), 'TEST / NOT FOR PUBLICATION', fill='#b4440b', font_size=38)
            draw.text((120, 440), day, fill='#555555', font_size=45)
            buf = io.BytesIO()
            im.save(buf, format='PNG')
            msg.add_attachment(buf.getvalue(), maintype='image', subtype='png', filename=f'{kind}_{day}.png')
        target = root / f'sample_{day}.eml'
        target.write_bytes(msg.as_bytes())
        print(f'サンプルを作成しました: {target}')
    elif args.command == 'instagram-login':
        from playwright.sync_api import sync_playwright
        print('このPCでInstagramの認証を行います。公開操作は行わないでください。')
        with portalocker.Lock(str(root / 'operations.lock'), timeout=1):
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(str(root / 'instagram-profile'), headless=False)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.goto('https://www.instagram.com/', wait_until='domcontentloaded')
                    input('ログインと追加認証を完了したら、ここでEnterを押してください: ')
                    flowfile = root / 'instagram-flow.json'
                    if flowfile.exists():
                        config = json.loads(flowfile.read_text(encoding='utf-8'))
                        for kind in ('feed', 'story'):
                            page.locator(config[kind]['account_marker']).wait_for(state='visible', timeout=10000)
                        store.runtime('instagram_status', '設定されたアカウント表示を確認済み：' + now().isoformat())
                        print('設定されたアカウント表示を確認しました。')
                    else:
                        store.runtime('instagram_status', '手動ログイン実施済み・操作設定未確認')
                        print('セッションを保存しました。操作設定はまだ未確認です。')
                finally:
                    context.close()


if __name__ == '__main__':
    main()
