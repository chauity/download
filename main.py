#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 下载器 —— IDM 风格图形界面（零依赖，仅标准库）

特性：
  - 多线程分块下载（服务器支持 Range 时自动加速）
  - 断点续传（暂停 / 重启程序后仍可继续）
  - 实时进度条 / 速度 / 剩余时间
  - 批量添加链接、按任务暂停 / 继续 / 取消 / 删除
  - 自定义保存目录与并发线程数

运行：python main.py   （需 Python 3.7+，安装时勾选 tkinter）
"""

import os
import json
import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext

from downloader import (DownloadTask, DownloadState, human_size,
                        human_speed, human_time)


class DownloaderApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WorkBuddy 下载器  ·  IDM 风格")
        self.geometry("840x580")

        self.save_dir = self._load_config().get('save_dir') or os.getcwd()
        self.num_threads = 4
        self.tasks = []          # 所有 DownloadTask
        self.rows = {}           # task -> 行控件字典

        self._build_ui()
        self._tick()

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        # 顶部工具栏
        top = ttk.Frame(self)
        top.pack(fill='x', padx=8, pady=6)
        ttk.Button(top, text="＋ 添加链接", command=self.add_urls).pack(side='left')
        ttk.Button(top, text="选择目录", command=self.choose_dir).pack(side='left', padx=4)
        ttk.Label(top, text="线程数:").pack(side='left', padx=(12, 2))
        self.threads_var = tk.StringVar(value=str(self.num_threads))
        self.threads_var.trace('w', lambda *a: self.on_threads_change())
        ttk.Spinbox(top, from_=1, to=16, width=4,
                     textvariable=self.threads_var).pack(side='left')
        for label, cmd in [("全部开始", self.all_start), ("全部暂停", self.all_pause),
                           ("全部取消", self.all_cancel), ("清空已完成", self.clear_done)]:
            ttk.Button(top, text=label, command=cmd).pack(side='left', padx=4)

        self.dir_label = ttk.Label(self, text=f"保存目录: {self.save_dir}", anchor='w')
        self.dir_label.pack(fill='x', padx=10, pady=(0, 4))

        # 列表区（Canvas + 滚动）
        list_frame = ttk.Frame(self)
        list_frame.pack(fill='both', expand=True, padx=8, pady=4)
        self.canvas = tk.Canvas(list_frame, highlightthickness=0)
        scroll = ttk.Scrollbar(list_frame, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.inner = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.inner, anchor='nw')
        self.inner.bind('<Configure>',
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        # 底部状态栏
        self.status = ttk.Label(self, text="就绪", anchor='w', relief='sunken')
        self.status.pack(fill='x', side='bottom')

        self._empty_hint()

    def _empty_hint(self):
        self.hint = ttk.Label(self.inner, text="暂无下载任务，点击「＋ 添加链接」开始",
                              foreground='gray')
        self.hint.pack(pady=24)

    def _on_mousewheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # ---------------- 配置持久化 ----------------
    def _config_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')

    def _load_config(self):
        try:
            with open(self._config_path(), 'r', encoding='utf-8') as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save_config(self):
        try:
            with open(self._config_path(), 'w', encoding='utf-8') as f:
                json.dump({'save_dir': self.save_dir,
                           'num_threads': self.num_threads},
                          f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def on_threads_change(self):
        try:
            self.num_threads = max(1, min(16, int(self.threads_var.get())))
            self._save_config()
        except ValueError:
            pass

    # ---------------- 操作 ----------------
    def choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.save_dir)
        if d:
            self.save_dir = d
            self.dir_label.config(text=f"保存目录: {self.save_dir}")
            self._save_config()

    def add_urls(self):
        win = tk.Toplevel(self)
        win.title("添加下载链接")
        win.geometry("540x430")
        win.transient(self)
        win.grab_set()
        ttk.Label(win, text="每行一个链接（可粘贴多个）：").pack(anchor='w', padx=12, pady=8)
        txt = scrolledtext.ScrolledText(win, height=10)
        txt.pack(fill='both', expand=True, padx=12)
        txt.focus_set()

        # —— 保存目录选择区（每个任务可单独指定，默认用全局目录）——
        dir_frame = ttk.LabelFrame(win, text="保存目录")
        dir_frame.pack(fill='x', padx=12, pady=(6, 4))
        use_default = tk.BooleanVar(value=True)

        def _browse():
            d = filedialog.askdirectory(initialdir=custom_entry.get() or self.save_dir)
            if d:
                custom_entry.delete(0, 'end')
                custom_entry.insert(0, d)

        def _toggle_default():
            state = 'disabled' if use_default.get() else 'normal'
            custom_entry.config(state=state)
            browse_btn.config(state=state)

        cb = ttk.Checkbutton(dir_frame, text="使用默认目录", variable=use_default,
                             command=_toggle_default)
        cb.pack(anchor='w', padx=6, pady=(4, 2))
        custom_row = ttk.Frame(dir_frame)
        custom_row.pack(fill='x', padx=6, pady=(0, 6))
        custom_entry = ttk.Entry(custom_row)
        custom_entry.insert(0, self.save_dir)
        custom_entry.config(state='disabled')
        custom_entry.pack(side='left', fill='x', expand=True, padx=(0, 4))
        browse_btn = ttk.Button(custom_row, text="浏览", width=8,
                                state='disabled', command=_browse)
        browse_btn.pack(side='right')

        def ok():
            urls = [u.strip() for u in txt.get('1.0', 'end').splitlines() if u.strip()]
            save_dir = self.save_dir if use_default.get() else custom_entry.get().strip()
            win.destroy()
            for u in urls:
                self.create_task(u, save_dir=save_dir)

        def cancel():
            win.destroy()

        btns = ttk.Frame(win)
        btns.pack(fill='x', padx=12, pady=10)
        ttk.Button(btns, text="开始下载", command=ok).pack(side='right')
        ttk.Button(btns, text="取消", command=cancel).pack(side='right', padx=6)

    def create_task(self, url, save_dir=None):
        if getattr(self, 'hint', None):
            self.hint.destroy()
            self.hint = None
        save_dir = save_dir or self.save_dir
        os.makedirs(save_dir, exist_ok=True)
        task = DownloadTask(url, save_dir, num_threads=self.num_threads,
                            on_progress=None)
        self.tasks.append(task)
        self._build_row(task)
        task.start()
        self._update_status()
        return task

    def _build_row(self, task):
        row = ttk.Frame(self.inner)
        row.pack(fill='x', padx=4, pady=4)

        head = ttk.Frame(row)
        head.pack(fill='x')
        name = ttk.Label(head, text=os.path.basename(task.save_path),
                         font=('', 10, 'bold'), anchor='w')
        name.pack(side='left', fill='x', expand=True)
        pause_btn = ttk.Button(head, text="暂停", width=6,
                               command=lambda: self.toggle_pause(task))
        pause_btn.pack(side='right', padx=2)
        cancel_btn = ttk.Button(head, text="取消", width=6,
                                 command=lambda: self.cancel_task(task))
        cancel_btn.pack(side='right', padx=2)
        del_btn = ttk.Button(head, text="删除", width=6,
                             command=lambda: self.del_task(task))
        del_btn.pack(side='right', padx=2)

        bar = ttk.Progressbar(row, orient='horizontal', length=100,
                              mode='determinate', maximum=100)
        bar.pack(fill='x', padx=2, pady=(3, 0))
        info = ttk.Label(row, text="", anchor='w', foreground='gray')
        info.pack(fill='x')

        self.rows[task] = {'row': row, 'name': name, 'pause': pause_btn,
                           'cancel': cancel_btn, 'del': del_btn,
                           'bar': bar, 'info': info}

    def toggle_pause(self, task):
        if task.state == DownloadState.DOWNLOADING:
            task.pause()
        elif task.state == DownloadState.PAUSED:
            task.resume()
        self._refresh_task(task)

    def cancel_task(self, task):
        task.cancel()
        self._refresh_task(task)
        self._update_status()

    def del_task(self, task):
        if task.state in (DownloadState.DOWNLOADING, DownloadState.PAUSED):
            task.cancel(remove_file=True)
        if task in self.rows:
            self.rows[task]['row'].destroy()
            del self.rows[task]
        if task in self.tasks:
            self.tasks.remove(task)
        if not self.tasks and not getattr(self, 'hint', None):
            self._empty_hint()
        self._update_status()

    def all_start(self):
        for t in self.tasks:
            if t.state == DownloadState.PAUSED:
                t.resume()
            elif t.state in (DownloadState.QUEUED, DownloadState.ERROR):
                t.start()
        self._tick_refresh()

    def all_pause(self):
        for t in self.tasks:
            if t.state == DownloadState.DOWNLOADING:
                t.pause()
        self._tick_refresh()

    def all_cancel(self):
        for t in self.tasks:
            if t.state in (DownloadState.DOWNLOADING, DownloadState.PAUSED, DownloadState.QUEUED):
                t.cancel()
        self._tick_refresh()

    def clear_done(self):
        for t in list(self.tasks):
            if t.state == DownloadState.COMPLETED:
                self.del_task(t)
        self._update_status()

    # ---------------- 刷新 ----------------
    def _update_status(self):
        active = sum(1 for t in self.tasks if t.state == DownloadState.DOWNLOADING)
        done = sum(1 for t in self.tasks if t.state == DownloadState.COMPLETED)
        self.status.config(text=f"任务总数: {len(self.tasks)}   |   下载中: {active}   |   已完成: {done}")

    def _refresh_task(self, task):
        w = self.rows.get(task)
        if not w:
            return
        st = task.state
        w['name'].config(text=os.path.basename(task.save_path))
        w['bar']['value'] = task.progress
        w['pause'].config(text="继续" if st == DownloadState.PAUSED else "暂停")

        if st == DownloadState.DOWNLOADING:
            txt = (f"{human_size(task.downloaded)} / {human_size(task.total)}   ·   "
                   f"{human_speed(task.speed)}   ·   ETA {human_time(task.eta)}")
        elif st == DownloadState.PAUSED:
            txt = f"{human_size(task.downloaded)} / {human_size(task.total)}   ·   已暂停"
        elif st == DownloadState.COMPLETED:
            v = "" if task.verified is None else (
                "   ·   校验通过 ✓" if task.verified else "   ·   校验失败 ✗")
            txt = f"{human_size(task.total)}   ·   完成{v}"
        elif st == DownloadState.CANCELED:
            txt = "已取消"
        elif st == DownloadState.ERROR:
            txt = f"错误: {task.error_msg[:80]}"
        elif st == DownloadState.QUEUED:
            txt = "排队中"
        else:
            txt = st.name
        w['info'].config(text=txt)

    def _tick(self):
        self._tick_refresh()
        self.after(300, self._tick)

    def _tick_refresh(self):
        for t in self.tasks:
            self._refresh_task(t)
        self._update_status()


if __name__ == '__main__':
    try:
        app = DownloaderApp()
        app.mainloop()
    except Exception:
        import traceback
        traceback.print_exc()
