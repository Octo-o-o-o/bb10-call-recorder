"""User-friendly bilingual Windows/Desktop helper for BB10 Call Recorder."""
import argparse
import json
import locale
import os
from pathlib import Path
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import webbrowser

from bar_installer import BUNDLED_BAR_REL
from desktop_paths import desktop_release_version, resource_root
from ssh_deploy import inspect_full_phone, install_all, stage_and_run

BG = '#F6F3EC'
CARD = '#FFFDFA'
BORDER = '#DCDAD0'
PRIMARY = '#9E4B2E'
PRIMARY_ACTIVE = '#843D24'
TEXT = '#1C201D'
MUTED = '#555B55'
WARN = '#B76546'
_PH_RE = re.compile(r'\{(\d+)\}')


def normalize_lang(tag):
    text = (tag or '').strip()
    if not text:
        return ''
    for sep in ('.', '@'):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text.replace('_', '-').lower().strip('-')


def load_desktop_packs(i18n_dir=None):
    target = Path(i18n_dir) if i18n_dir else (resource_root() / 'i18n/desktop')
    packs = {}
    if not target.is_dir():
        return packs
    for path in sorted(target.glob('*.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(data, dict) or not isinstance(data.get('strings'), dict):
            continue
        meta = data.get('_meta') if isinstance(data.get('_meta'), dict) else {}
        code = normalize_lang(str(meta.get('code') or path.stem))
        if code:
            packs[code] = {'_meta': meta, 'strings': data['strings']}
    return packs


def resolve_lang_tag(tag, packs):
    norm = normalize_lang(tag)
    if not norm or norm in ('c', 'posix', 'auto', 'system'):
        return 'en' if 'en' in packs else (next(iter(packs)) if packs else 'en')
    if norm in packs:
        return norm
    if norm in ('zh-hant', 'zh-tw', 'zh-hk', 'zh-mo'):
        if 'zh-hant' in packs:
            return 'zh-hant'
        if 'zh' in packs:
            return 'zh'
    primary = norm.split('-', 1)[0]
    if primary in ('zh', 'zho', 'chi', 'cmn', 'yue') and 'zh' in packs:
        return 'zh'
    if primary in packs:
        return primary
    return 'en' if 'en' in packs else (next(iter(packs)) if packs else 'en')


def detect_default_lang(packs):
    for env_key in ('BB10_RECORDER_LANG', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        val = os.environ.get(env_key, '').strip()
        if val:
            return resolve_lang_tag(val, packs)
    try:
        loc, _ = locale.getlocale()
    except Exception:
        loc = None
    if loc:
        return resolve_lang_tag(loc, packs)
    return 'en' if 'en' in packs else (next(iter(packs)) if packs else 'en')


def sorted_pack_codes(packs):
    head = [c for c in ('en', 'zh') if c in packs]
    return head + sorted(c for c in packs if c not in head)


def format_str(packs, lang, key, *params):
    text = (packs.get(lang) or {}).get('strings', {}).get(key)
    if not text:
        text = (packs.get('en') or {}).get('strings', {}).get(key)
    if not text:
        text = key
    if params:
        def _sub(match):
            idx = int(match.group(1))
            return str(params[idx]) if 0 <= idx < len(params) else match.group(0)
        text = _PH_RE.sub(_sub, text)
    return text


class RecorderDesktopApp:
    def __init__(self, root_win):
        self.root = root_win
        self.res_root = resource_root()
        self.project = json.loads((self.res_root / 'project.json').read_text(encoding='utf-8'))
        self.release_ver = desktop_release_version(self.project)
        self.packs = load_desktop_packs(self.res_root / 'i18n/desktop')
        self.lang_codes = sorted_pack_codes(self.packs) or ['en']
        self.lang = detect_default_lang(self.packs)
        self.busy = False
        self.custom_ssh = ''
        self.last_status = None
        self.queue = queue.Queue()
        self._images = {}

        self.root.configure(bg=BG)
        self.root.geometry('760x580')
        self.root.minsize(680, 520)
        icon_ico = self.res_root / 'assets/app.ico'
        if icon_ico.is_file():
            try:
                self.root.iconbitmap(str(icon_ico))
            except Exception:
                pass

        self._build_ui()
        self._apply_lang()
        self.root.after(50, self._poll_queue)

    def t(self, key, *params):
        return format_str(self.packs, self.lang, key, *params)

    def _load_image(self, rel_path):
        if rel_path not in self._images:
            full = self.res_root / rel_path
            if full.is_file():
                self._images[rel_path] = tk.PhotoImage(file=str(full))
            else:
                self._images[rel_path] = None
        return self._images[rel_path]

    def _build_ui(self):
        top = tk.Frame(self.root, bg=BG, padx=24, pady=18)
        top.pack(fill='x')

        title_col = tk.Frame(top, bg=BG)
        title_col.pack(side='left', fill='x', expand=True)
        self.lbl_title = tk.Label(title_col, font=('Segoe UI', 16, 'bold'), fg=PRIMARY, bg=BG, anchor='w')
        self.lbl_title.pack(fill='x')
        self.lbl_sub = tk.Label(title_col, font=('Segoe UI', 9), fg=MUTED, bg=BG, anchor='w')
        self.lbl_sub.pack(fill='x', pady=(2, 0))

        btn_col = tk.Frame(top, bg=BG)
        btn_col.pack(side='right')
        self.btn_octo = tk.Button(
            btn_col, command=self.open_support_dialog,
            bg=PRIMARY, fg='#FFFDFA', activebackground=PRIMARY_ACTIVE, activeforeground='#FFFDFA',
            relief='flat', padx=12, pady=6, font=('Segoe UI', 9, 'bold'), cursor='hand2',
        )
        self.btn_octo.pack(side='left', padx=(0, 8))
        self.btn_lang = tk.Button(
            btn_col, command=self.toggle_language,
            bg=CARD, fg=TEXT, relief='solid', bd=1, padx=10, pady=5, font=('Segoe UI', 9), cursor='hand2',
        )
        self.btn_lang.pack(side='left')

        # Status Card
        self.card_conn = tk.Frame(self.root, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=20, pady=16)
        self.card_conn.pack(fill='x', padx=24, pady=(0, 14))

        conn_hdr = tk.Frame(self.card_conn, bg=CARD)
        conn_hdr.pack(fill='x')
        self.lbl_conn_hdr = tk.Label(conn_hdr, font=('Segoe UI', 11, 'bold'), fg=PRIMARY, bg=CARD)
        self.lbl_conn_hdr.pack(side='left')

        self.btn_ssh = tk.Button(
            conn_hdr, command=self.choose_ssh_config,
            bg=BG, fg=TEXT, relief='flat', padx=10, pady=4, font=('Segoe UI', 9), cursor='hand2',
        )
        self.btn_ssh.pack(side='right', padx=(6, 0))
        self.btn_check = tk.Button(
            conn_hdr, command=self.check_phone,
            bg=BG, fg=PRIMARY, relief='solid', bd=1, padx=12, pady=4, font=('Segoe UI', 9, 'bold'), cursor='hand2',
        )
        self.btn_check.pack(side='right')

        self.lbl_status = tk.Label(
            self.card_conn, font=('Segoe UI', 10), fg=TEXT, bg=CARD,
            justify='left', anchor='w', wraplength=670,
        )
        self.lbl_status.pack(fill='x', pady=(12, 0))

        # Actions Card
        self.card_act = tk.Frame(self.root, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=20, pady=16)
        self.card_act.pack(fill='both', expand=True, padx=24, pady=(0, 20))

        self.lbl_act_hdr = tk.Label(self.card_act, font=('Segoe UI', 11, 'bold'), fg=PRIMARY, bg=CARD, anchor='w')
        self.lbl_act_hdr.pack(fill='x', pady=(0, 12))

        self.btn_install_all = tk.Button(
            self.card_act, command=self.run_install_all,
            bg=PRIMARY, fg='#FFFDFA', activebackground=PRIMARY_ACTIVE, activeforeground='#FFFDFA',
            relief='flat', pady=10, font=('Segoe UI', 10, 'bold'), cursor='hand2',
        )
        self.btn_install_all.pack(fill='x', pady=(0, 8))

        row2 = tk.Frame(self.card_act, bg=CARD)
        row2.pack(fill='x', pady=(0, 8))
        self.btn_install_svc = tk.Button(
            row2, command=self.run_install_service,
            bg=BG, fg=TEXT, relief='solid', bd=1, pady=7, font=('Segoe UI', 9), cursor='hand2',
        )
        self.btn_install_svc.pack(side='left', fill='x', expand=True, padx=(0, 6))
        self.btn_toggle_tap = tk.Button(
            row2, command=self.run_toggle_tap,
            bg=BG, fg=TEXT, relief='solid', bd=1, pady=7, font=('Segoe UI', 9), cursor='hand2',
        )
        self.btn_toggle_tap.pack(side='left', fill='x', expand=True, padx=(6, 0))

        self.btn_where = tk.Button(
            self.card_act, command=self.show_where_info,
            bg=BG, fg=PRIMARY, relief='flat', pady=7, font=('Segoe UI', 9), cursor='hand2',
        )
        self.btn_where.pack(fill='x', pady=(0, 10))

        self.lbl_tip = tk.Label(
            self.card_act, font=('Segoe UI', 9), fg=MUTED, bg=CARD,
            justify='left', anchor='w', wraplength=670,
        )
        self.lbl_tip.pack(fill='x', pady=(4, 0))

    def _apply_lang(self):
        self.root.title(self.t('window_title') + '  v' + self.release_ver)
        self.lbl_title.configure(text=self.t('window_title'))
        self.lbl_sub.configure(text=self.t('subtitle') + '  ·  v' + self.release_ver + ' / BAR ' + self.project['mobile_version'])
        self.btn_octo.configure(text=self.t('octolab_btn'))
        meta = (self.packs.get(self.lang) or {}).get('_meta') or {}
        lang_disp = meta.get('native_name') or meta.get('name') or self.lang
        self.btn_lang.configure(text=self.t('lang_btn', lang_disp))
        self.lbl_conn_hdr.configure(text=self.t('conn_card'))
        self.btn_check.configure(text=self.t('check_btn'))
        self.btn_ssh.configure(text=self.t('choose_ssh_btn'))
        self.lbl_act_hdr.configure(text=self.t('action_card'))
        self.btn_install_all.configure(text=self.t('install_all_btn'))
        self.btn_install_svc.configure(text=self.t('install_svc_btn'))
        self.btn_where.configure(text=self.t('where_btn'))
        self.lbl_tip.configure(text=self.t('tip_sachesi'))
        self._refresh_status_text()

    def _refresh_status_text(self):
        tap_on = bool(self.last_status and self.last_status.get('volte_tap_configured'))
        self.btn_toggle_tap.configure(text=self.t('toggle_tap_off' if tap_on else 'toggle_tap_on'))
        if not self.last_status:
            self.lbl_status.configure(text=self.t('not_checked'), fg=MUTED)
            return
        st = self.last_status
        app = st.get('mobile_app') or {}
        variant = app.get('variant', 'BB10')
        os_ver = app.get('os_version', '10.3.3')
        app_state = app.get('state', 'unknown')
        rec_count = len(st.get('recordings') or [])
        svc_alive = st.get('daemon_alive')
        cfg = st.get('config') or {}
        auto_on = bool(cfg.get('enabled', True) and cfg.get('trigger_mode', 'auto') == 'auto')
        led_on = bool(cfg.get('led_indicator', False))
        engine = 'VoLTE Digital + QSA' if st.get('volte_tap_configured') else 'QSA 16kHz (+18 dB)'
        if svc_alive:
            svc_txt = self.t('status_svc_running', st.get('daemon_pid'))
        else:
            svc_txt = self.t('status_svc_stopped' if st.get('installed') else 'status_svc_uninstalled')
        app_txt = self.t('status_app_installed', app.get('version', '')) if app_state == 'installed' else (
            self.t('status_svc_uninstalled') if app_state == 'absent' else app_state
        )
        auto_txt = self.t('status_auto_on' if auto_on else 'status_auto_off')
        led_txt = self.t('status_led_on' if led_on else 'status_led_off')
        lines = [
            self.t('status_line_1', variant, os_ver, st.get('free_mb', '?')),
            self.t('status_line_2', app_txt, svc_txt),
            self.t('status_line_3', auto_txt, led_txt),
            self.t('status_line_4', engine, rec_count, st.get('output_folder', '')),
        ]
        self.lbl_status.configure(text='\n'.join(lines), fg=TEXT)

    def _set_busy(self, flag, msg=''):
        self.busy = flag
        state = 'disabled' if flag else 'normal'
        has_bar = (self.res_root / BUNDLED_BAR_REL).is_file()
        self.btn_check.configure(state=state)
        self.btn_ssh.configure(state=state)
        self.btn_install_all.configure(state=('normal' if (not flag and has_bar) else 'disabled'))
        self.btn_install_svc.configure(state=state)
        self.btn_toggle_tap.configure(state=state)
        if flag and msg:
            self.lbl_status.configure(text=msg, fg=PRIMARY)

    def toggle_language(self):
        if len(self.lang_codes) > 1:
            idx = self.lang_codes.index(self.lang) if self.lang in self.lang_codes else 0
            self.lang = self.lang_codes[(idx + 1) % len(self.lang_codes)]
        self._apply_lang()

    def choose_ssh_config(self):
        chosen = filedialog.askopenfilename(title=self.t('ssh_dialog_title'))
        if chosen:
            self.custom_ssh = chosen
            self.check_phone()

    def _start_task(self, busy_msg, fn, done_notice_key=''):
        if self.busy:
            return
        self._set_busy(True, busy_msg)

        def worker():
            try:
                data = fn()
                self.queue.put(('ok', data, done_notice_key))
            except Exception as exc:
                self.queue.put(('err', str(exc), ''))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_queue(self):
        try:
            while True:
                kind, payload, notice_key = self.queue.get_nowait()
                self._set_busy(False)
                if kind == 'ok':
                    self.last_status = payload
                    self._refresh_status_text()
                    if notice_key:
                        messagebox.showinfo(self.t('window_title'), self.t(notice_key))
                else:
                    msg = self.t('err_no_ssh') if 'no_paired_ssh_config' in payload else (self.t('err_prefix') + payload)
                    self.lbl_status.configure(text=msg, fg=WARN)
        except queue.Empty:
            pass
        self.root.after(50, self._poll_queue)

    def check_phone(self):
        self._start_task(self.t('checking'), lambda: inspect_full_phone(custom_config=self.custom_ssh))

    def run_install_all(self):
        self._start_task(self.t('installing_all'), lambda: install_all(custom_config=self.custom_ssh), 'ok_installed_all')

    def run_install_service(self):
        def task():
            stage_and_run('install', custom_config=self.custom_ssh)
            stage_and_run('set-config', {'consent_acknowledged': True, 'enabled': True},
                          custom_config=self.custom_ssh)
            return inspect_full_phone(custom_config=self.custom_ssh)

        self._start_task(self.t('installing_svc'), task, 'ok_installed_svc')

    def run_toggle_tap(self):
        target = not bool(self.last_status and self.last_status.get('volte_tap_configured'))

        def task():
            stage_and_run('set-volte-tap', {'enabled': target}, custom_config=self.custom_ssh)
            return inspect_full_phone(custom_config=self.custom_ssh)

        self._start_task(self.t('toggling_tap'), task)

    def show_where_info(self):
        messagebox.showinfo(self.t('where_title'), self.t('where_body'))

    def open_support_dialog(self):
        win = tk.Toplevel(self.root)
        win.title(self.t('support_title'))
        win.configure(bg=BG)
        win.geometry('540x610')
        win.transient(self.root)

        wrap = tk.Frame(win, bg=BG, padx=24, pady=20)
        wrap.pack(fill='both', expand=True)

        hdr = tk.Frame(wrap, bg=BG)
        hdr.pack(fill='x')
        fav = self._load_image('assets/support/octoooo-favicon.png')
        if fav is not None:
            lbl_icon = tk.Label(hdr, image=fav, bg=BG)
            lbl_icon.pack(side='left', padx=(0, 10))
        tk.Label(hdr, text=self.t('support_heading'), font=('Segoe UI', 14, 'bold'), fg=PRIMARY, bg=BG).pack(side='left')

        tk.Label(
            wrap, text=self.t('support_story'), font=('Segoe UI', 9),
            fg=MUTED, bg=BG, justify='left', anchor='w', wraplength=480,
        ).pack(fill='x', pady=(10, 12))

        links = tk.Frame(wrap, bg=BG)
        links.pack(fill='x', pady=(0, 14))
        for label_key, url in (
            ('support_star', 'https://github.com/Octo-o-o-o/bb10-call-recorder'),
            ('support_studio', 'https://octoooo.com/'),
            ('support_volte', 'https://bb10-volte.octoooo.com/'),
        ):
            tk.Button(
                links, text=self.t(label_key),
                command=lambda u=url: webbrowser.open(u),
                bg=CARD, fg=PRIMARY, relief='solid', bd=1, padx=10, pady=5,
                font=('Segoe UI', 9, 'bold'), cursor='hand2',
            ).pack(side='left', padx=(0, 8))

        qr_card = tk.Frame(wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=14)
        qr_card.pack(fill='both', expand=True)
        tk.Label(qr_card, text=self.t('support_coffee'), font=('Segoe UI', 10, 'bold'), fg=PRIMARY, bg=CARD).pack(anchor='w')

        provider_var = tk.StringVar(value='alipay')
        amount_var = tk.StringVar(value='custom')

        sel_row = tk.Frame(qr_card, bg=CARD)
        sel_row.pack(fill='x', pady=(8, 6))
        tk.Radiobutton(sel_row, text=self.t('support_alipay'), variable=provider_var, value='alipay', bg=CARD).pack(side='left')
        tk.Radiobutton(sel_row, text=self.t('support_wechat'), variable=provider_var, value='wechat', bg=CARD).pack(side='left', padx=(12, 0))

        amt_row = tk.Frame(qr_card, bg=CARD)
        amt_row.pack(fill='x', pady=(0, 8))
        for val, text in (('custom', self.t('support_custom')), ('9_90', '¥9.90'), ('19_90', '¥19.90'), ('29_90', '¥29.90')):
            tk.Radiobutton(amt_row, text=text, variable=amount_var, value=val, bg=CARD).pack(side='left', padx=(0, 10))

        qr_label = tk.Label(qr_card, bg=CARD)
        qr_label.pack(pady=6)

        def update_qr(*_args):
            rel = 'assets/support/' + provider_var.get() + '-' + amount_var.get() + '.png'
            img = self._load_image(rel)
            if img is not None:
                qr_label.configure(image=img, text='')
            else:
                qr_label.configure(image='', text=rel)

        provider_var.trace_add('write', update_qr)
        amount_var.trace_add('write', update_qr)
        update_qr()

        tk.Label(
            wrap, text=self.t('support_note'), font=('Segoe UI', 8),
            fg=MUTED, bg=BG, justify='left', anchor='w', wraplength=480,
        ).pack(fill='x', pady=(10, 0))


def run_self_test():
    win = tk.Tk()
    win.withdraw()
    app = RecorderDesktopApp(win)
    t0 = time.perf_counter()
    win.update_idletasks()
    app.toggle_language()
    app.toggle_language()
    win.update_idletasks()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    fav = (resource_root() / 'assets/support/octoooo-favicon.png').is_file()
    win.destroy()
    return {'self_test': 'ok', 'ui_update_ms': elapsed_ms, 'support_assets_present': fav}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true', help='Verify GUI initialization and bundled assets')
    args = parser.parse_args(argv)
    if args.self_test:
        print(json.dumps(run_self_test()))
        return 0
    win = tk.Tk()
    RecorderDesktopApp(win)
    win.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
