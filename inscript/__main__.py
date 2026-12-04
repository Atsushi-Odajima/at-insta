import argparse
import getpass
import io
import json
import os
import socket
from email.message import EmailMessage
from pathlib import Path

import portalocker
from PIL import Image, ImageDraw
from werkzeug.security import generate_password_hash

from .core import ACCOUNT, Store, now


def main():
    parser = argparse.ArgumentParser(description='In Script')
    parser.add_argument('command', choices=['setup', 'serve', 'sample', 'instagram-login'])
    parser.add_argument('--data', default=os.environ.get('INSCRIPT_DATA', 'data'))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    root = Path(args.data).resolve()
    store = Store(root)
    if args.command == 'setup':
        print('In Script / 管理パスワードの設定（12文字以上）')
        password = getpass.getpass('パスワード: ')
        if len(password) < 12 or password != getpass.getpass('確認: '):
            raise SystemExit('12文字以上、同じパスワードを2回入力してください。')
        (root / 'admin.hash').write_text(generate_password_hash(password), encoding='ascii')
        print('設定しました。次は「起動.cmd」を実行してください。')
    elif args.command == 'serve':
        if not (root / 'admin.hash').exists():
            raise SystemExit('先にセットアップ.cmdを実行してください。')
        from .web import create_app
        from waitress import serve
        # One server/worker per data directory; guard startup recovery as well.
        with portalocker.Lock(str(root / 'server.lock'), timeout=1):
            app = create_app(root)
            app.extensions['engine'].start()
            print(f'In Script: http://127.0.0.1:{args.port}')
            if args.host == '0.0.0.0':
                print('LAN公開モードです。信頼できるネットワークのみで使用してください。')
            serve(app, host=args.host, port=args.port, threads=6)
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
