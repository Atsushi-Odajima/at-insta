"""No invented Instagram selectors: live flows must be observed and configured locally."""
import json
from pathlib import Path

from .core import Invalid


class NeedsUser(Exception):
    pass


def read_flow(root, kind):
    path = Path(root) / 'instagram-flow.json'
    if not path.exists():
        raise NeedsUser('Instagramの実画面で操作手順が未設定です。READMEの本番接続手順を確認してください。')
    try:
        config = json.loads(path.read_text(encoding='utf-8'))
        flow = config[kind]
        if not config.get('verified_by_operator') or not config.get('account'):
            raise ValueError()
        for field in ('account_marker', 'ready', 'submit', 'success'):
            if not isinstance(flow.get(field), str) or not flow[field]:
                raise ValueError()
        if not isinstance(flow.get('steps'), list) or len(flow['steps']) > 30:
            raise ValueError()
        for step in flow['steps']:
            if step.get('action') not in ('click', 'upload', 'caption', 'wait') or not step.get('selector'):
                raise ValueError()
        actions = [step['action'] for step in flow['steps']]
        if actions.count('upload') != 1 or (kind == 'feed' and actions.count('caption') != 1):
            raise ValueError()
        if kind == 'story' and 'caption' in actions:
            raise ValueError()
        if any(step['selector'] == flow['submit'] for step in flow['steps']):
            raise ValueError()
        if flow['success'] in (flow['ready'], flow['account_marker'], flow['submit']):
            raise ValueError()
        return flow
    except Exception:
        raise NeedsUser('Instagram操作設定の検証が必要です。') from None


def publish(store, job, kind, before_submit):
    """Only final submit is after durable running state. Errors after that stay unknown."""
    flow = read_flow(store.root, kind)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(store.root / 'instagram-profile'), headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(15000)
            page.goto('https://www.instagram.com/', wait_until='domcontentloaded')
            page.locator(flow['account_marker']).wait_for(state='visible')
            for selector in flow.get('blocked', []):
                if page.locator(selector).is_visible():
                    raise NeedsUser('Instagramで追加認証または制限が表示されています。')
            for step in flow['steps']:
                locator = page.locator(step['selector'])
                action = step['action']
                if action == 'click':
                    locator.click()
                elif action == 'upload':
                    locator.set_input_files(str(store.root / 'assets' / job[kind + '_path']))
                elif action == 'caption':
                    if kind != 'feed':
                        raise NeedsUser('ストーリーのキャプション操作は設定できません。')
                    locator.fill(job['caption'])
                elif action == 'wait':
                    locator.wait_for(state='visible')
            page.locator(flow['ready']).wait_for(state='visible')
            if page.locator(flow['success']).is_visible():
                raise NeedsUser('成功判定が公開前に一致しています。操作設定を修正してください。')
            before_submit()
            page.locator(flow['submit']).click()
            page.locator(flow['success']).wait_for(state='visible', timeout=45000)
        finally:
            context.close()
