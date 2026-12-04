"""Windows control window for the private In Script server."""

import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tkinter import messagebox, ttk

from .private_access import (
    LOCAL_PORT, LOCAL_URL, PrivateAccessError, status, tailscale_executable,
    windows_executable,
)

APP_DIR = Path(__file__).resolve().parent.parent
ORANGE = '#b54510'


def server_running():
    connection = HTTPConnection('127.0.0.1', LOCAL_PORT, timeout=0.3)
    try:
        connection.request('GET', '/health')
        response = connection.getresponse()
        return response.status == 200 and response.read(32) == b'In Script'
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


class Desktop:
    def __init__(self, window, data):
        self.window, self.data = window, data
        self.python = Path(sys.executable).with_name('python.exe')
        self.server = None
        self.stopping = False
        self.was_running = False
        self.open_on_start = True
        self.private_results = queue.SimpleQueue()
        self.probing = False

        window.title('In Script — サーバー管理')
        window.minsize(565, 480)
        window.configure(background='white')
        window.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(window)
        style.configure('TFrame', background='white')
        style.configure('TLabel', background='white', foreground='#252525', font=('Yu Gothic UI', 11))
        style.configure('TButton', padding=(10, 6), font=('Yu Gothic UI', 10))
        style.configure('Title.TLabel', font=('Segoe UI', 27, 'bold'))
        style.configure('Section.TLabel', font=('Yu Gothic UI', 13, 'bold'))
        style.configure('Status.TLabel', foreground=ORANGE)

        frame = ttk.Frame(window, padding=26)
        frame.pack(fill='both', expand=True)
        tk.Frame(frame, background='#ed651f', height=3).pack(fill='x', pady=(0, 14))
        ttk.Label(frame, text='In Script', style='Title.TLabel').pack(anchor='w')
        ttk.Label(frame, text='このPCでサーバーを実行します。').pack(anchor='w', pady=(1, 18))
        ttk.Label(frame, text='サーバー', style='Section.TLabel').pack(anchor='w')
        self.server_text = tk.StringVar(value='確認中')
        ttk.Label(frame, textvariable=self.server_text, style='Status.TLabel', wraplength=510).pack(anchor='w')

        server_actions = ttk.Frame(frame)
        server_actions.pack(fill='x', pady=(7, 20))
        self.open_button = ttk.Button(server_actions, text='管理画面を開く', command=self.open_dashboard, state='disabled')
        self.open_button.pack(side='left')
        self.start_button = ttk.Button(server_actions, text='起動', command=self.start_server)
        self.start_button.pack(side='left', padx=6)
        self.stop_button = ttk.Button(server_actions, text='停止', command=self.stop_server, state='disabled')
        self.stop_button.pack(side='left')
        ttk.Button(server_actions, text='最小化', command=window.iconify).pack(side='right')

        ttk.Separator(frame).pack(fill='x', pady=(0, 14))
        ttk.Label(frame, text='iPhoneからの非公開アクセス', style='Section.TLabel').pack(anchor='w')
        self.private_text = tk.StringVar(value='Tailscaleの状態を確認中')
        ttk.Label(frame, textvariable=self.private_text, wraplength=510).pack(anchor='w', pady=(3, 5))
        self.private_address = tk.StringVar()
        ttk.Entry(frame, textvariable=self.private_address, state='readonly').pack(fill='x')

        phone_actions = ttk.Frame(frame)
        phone_actions.pack(fill='x', pady=(8, 12))
        self.setup_button = ttk.Button(phone_actions, text='接続を設定', command=self.setup_remote)
        self.setup_button.pack(side='left')
        self.copy_button = ttk.Button(phone_actions, text='URLをコピー', command=self.copy_url, state='disabled')
        self.copy_button.pack(side='left', padx=6)
        ttk.Button(phone_actions, text='再確認', command=self.probe_private).pack(side='left')
        ttk.Label(frame, text='iPhoneでTailscaleを接続し、表示されたURLをSafariで開きます。'
                  '\nPCの電源とIn Scriptの稼働が必要です。', wraplength=510).pack(anchor='w')

        self.start_server()
        self.probe_private()
        self.check_server()

    def start_server(self):
        if self.server and self.server.poll() is None:
            return
        if server_running():
            return
        if not (self.data / 'admin.hash').is_file():
            self.server_text.set('初回は「管理パスワード設定.cmd」を実行してください。')
            return
        self.open_on_start = True
        self.stopping = False
        self.server_text.set('サーバーを起動中…')
        try:
            with (self.data / 'desktop-server.log').open('ab') as log:
                self.server = subprocess.Popen(
                    [str(self.python), '-u', '-m', 'inscript', 'serve',
                     '--private-proxy', '--managed', '--data', str(self.data)],
                    cwd=APP_DIR, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
        except OSError:
            self.server_text.set('サーバーを起動できません。「セットアップ.cmd」を確認してください。')

    def check_server(self):
        running = server_running()
        owns_process = self.server is not None and self.server.poll() is None
        self.open_button.configure(state='normal' if running else 'disabled')
        self.start_button.configure(state='disabled' if owns_process or running else 'normal')
        self.stop_button.configure(state='normal' if owns_process and not self.stopping else 'disabled')
        self.copy_button.configure(state='normal' if running and self.private_address.get() else 'disabled')
        if self.stopping:
            self.server_text.set('停止処理中…' if owns_process else '停止中')
        elif running:
            self.server_text.set('稼働中' if owns_process else '稼働中（別の起動ウィンドウで管理されています）')
            if self.open_on_start:
                self.open_on_start = False
                self.open_dashboard()
        elif self.was_running:
            self.server_text.set('停止中')
        elif self.server is not None and not owns_process:
            self.server_text.set('停止中。起動できない場合は、既存の起動ウィンドウを閉じて再試行してください。')
        self.was_running = running
        try:
            address, detail = self.private_results.get_nowait()
            self.private_address.set(address)
            self.private_text.set(detail)
            self.probing = False
        except queue.Empty:
            pass
        self.window.after(850, self.check_server)

    def open_dashboard(self):
        chrome = windows_executable('chrome', 'Google/Chrome/Application/chrome.exe')
        edge = windows_executable('msedge', 'Microsoft/Edge/Application/msedge.exe')
        for executable, profile in ((chrome, 'desktop-chrome'), (edge, 'desktop-browser')):
            if not executable:
                continue
            try:
                subprocess.Popen(
                    [executable, f'--app={LOCAL_URL}', f'--user-data-dir={self.data / profile}',
                     '--no-first-run', '--no-default-browser-check'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                return
            except OSError:
                continue
        webbrowser.open(LOCAL_URL)

    def stop_server(self):
        if self.server and self.server.poll() is None and messagebox.askyesno(
            'In Scriptを停止', 'iPhoneからの接続と予約処理が停止します。実行中の投稿がないことを確認しましたか？',
            parent=self.window,
        ):
            self.stopping = True
            self.server.stdin.close()
            self.server_text.set('停止処理中…')

    def close(self):
        if self.server and self.server.poll() is None:
            self.window.iconify()
        else:
            self.window.destroy()

    def probe_private(self):
        if self.probing:
            return
        self.probing = True
        self.private_text.set('Tailscaleの状態を確認中…')
        self.private_address.set('')

        def read():
            try:
                address = status(tailscale_executable())
                note = '接続設定済み。同じTailscaleネットワークの端末から利用できます。' if address else '「接続を設定」を押すと非公開URLを作成できます。'
                self.private_results.put((address or '', note))
            except PrivateAccessError as error:
                self.private_results.put(('', str(error)))

        threading.Thread(target=read, daemon=True).start()

    def setup_remote(self):
        if not tailscale_executable():
            webbrowser.open('https://tailscale.com/download')
            return
        try:
            process = subprocess.Popen(
                [str(self.python), '-m', 'inscript', 'private-setup'], cwd=APP_DIR,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
        except OSError:
            self.private_text.set('設定ウィンドウを開けませんでした。')
            return
        self.setup_button.configure(state='disabled')

        def check_finished():
            if process.poll() is None:
                self.window.after(800, check_finished)
            else:
                self.setup_button.configure(state='normal')
                self.probe_private()

        self.window.after(800, check_finished)

    def copy_url(self):
        address = self.private_address.get()
        if address:
            self.window.clipboard_clear()
            self.window.clipboard_append(address)
            self.private_text.set('URLをコピーしました。iPhoneのSafariで開いてください。')


def run(data):
    window = tk.Tk()
    Desktop(window, data)
    window.mainloop()
