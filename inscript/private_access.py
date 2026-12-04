"""Manage a single private HTTPS entry point for this Windows host."""

import json
import os
import shutil
import subprocess
from pathlib import Path

LOCAL_PORT = 8765
PRIVATE_PORT = 8443
LOCAL_URL = f'http://127.0.0.1:{LOCAL_PORT}'


class PrivateAccessError(Exception):
    pass


def windows_executable(name, relative_path):
    for folder in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        if base := os.environ.get(folder):
            path = Path(base) / relative_path
            if path.is_file():
                return str(path)
    return shutil.which(name)


def tailscale_executable():
    return windows_executable('tailscale', 'Tailscale/tailscale.exe')


def read_tailscale(executable, *args):
    try:
        result = subprocess.run(
            [executable, *args, '--json'], capture_output=True, encoding='utf-8',
            errors='replace', timeout=5, check=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        data = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise PrivateAccessError('Tailscaleの状態を確認できません。Windows側で接続を確認してください。') from None
    if data is None and args == ('serve', 'status'):
        return {}
    if not isinstance(data, dict):
        raise PrivateAccessError('Tailscaleの状態を確認できません。')
    return data


def private_url(config, hostname):
    endpoint = f'{hostname}:{PRIVATE_PORT}'
    handler = config.get('Web', {}).get(endpoint, {}).get('Handlers', {}).get('/', {})
    backend = handler.get('Proxy')
    tcp = config.get('TCP', {}).get(str(PRIVATE_PORT), {})
    if config.get('AllowFunnel', {}).get(endpoint):
        raise PrivateAccessError('8443番に公開設定があります。iPhone用の接続先には使用できません。')
    if backend in (LOCAL_URL, f'{LOCAL_URL}/') and tcp.get('HTTPS'):
        return f'https://{endpoint}/'
    if tcp or endpoint in config.get('Web', {}):
        raise PrivateAccessError('Tailscaleの8443番は別の設定で使用されています。')
    return None


def status(executable):
    if not executable:
        raise PrivateAccessError('WindowsにTailscaleをインストールしてください。')
    connection = read_tailscale(executable, 'status')
    hostname = (connection.get('Self') or {}).get('DNSName', '').rstrip('.').lower()
    if connection.get('BackendState') != 'Running' or not hostname.endswith('.ts.net'):
        raise PrivateAccessError('WindowsのTailscaleにログインして接続してください。')
    if any(char not in 'abcdefghijklmnopqrstuvwxyz0123456789-.' for char in hostname):
        raise PrivateAccessError('Tailscaleの接続先名を確認できません。')
    return private_url(read_tailscale(executable, 'serve', 'status'), hostname)


def setup_private_access():
    executable = tailscale_executable()
    try:
        if url := status(executable):
            print(f'iPhoneのSafariで開くURL: {url}')
            return
    except PrivateAccessError as error:
        print(error)
        return
    print('同じTailscaleネットワーク内に限り、In Scriptへ接続できるように設定します。')
    print('HTTPSの設定を求められた場合は表示された案内に従ってください。', flush=True)
    try:
        result = subprocess.run([
            executable, 'serve', '--bg', f'--https={PRIVATE_PORT}', LOCAL_URL,
        ])
    except OSError:
        print('Tailscaleの設定を開始できませんでした。')
        return
    if result.returncode:
        print('設定が完了しませんでした。上に表示された案内を確認して、もう一度実行してください。')
