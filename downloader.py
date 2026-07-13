"""
多线程分块下载核心引擎（零依赖，仅使用 Python 标准库）

特性：
  - 基于 HTTP Range 的多线程分块下载（服务器支持时自动加速）
  - 断点续传：暂停 / 网络中断后，从已下载位置继续，不从头来
  - 实时进度 / 速度 / 剩余时间回调
  - 暂停 / 继续 / 取消
  - 文件名自动推断、同名冲突自动加 (1)(2) 后缀
  - 可选哈希校验（下载完成后比对）

作者：WorkBuddy 下载器
"""

import os
import re
import json
import time
import threading
from enum import Enum, auto
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from urllib.parse import unquote, urlparse
import hashlib


class DownloadState(Enum):
    QUEUED = auto()
    DOWNLOADING = auto()
    PAUSED = auto()
    COMPLETED = auto()
    CANCELED = auto()
    ERROR = auto()


def human_size(n):
    """把字节数转成人类可读字符串，如 12.34 MB。"""
    if n < 0:
        n = 0
    units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
    f = float(n)
    for u in units:
        if f < 1024 or u == units[-1]:
            if u == 'B':
                return f"{int(n)} B"
            return f"{f:.2f} {u}"
        f /= 1024


def human_speed(bps):
    return human_size(bps) + "/s"


def human_time(seconds):
    if seconds <= 0 or seconds == float('inf'):
        return "--"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _extract_filename(url, content_disposition=None):
    """从 URL 或 Content-Disposition 头推断文件名。"""
    if content_disposition:
        m = re.search(r"filename\*=UTF-8''(.+)", content_disposition, re.I)
        if m:
            return unquote(m.group(1))
        m = re.search(r'filename="?([^";]+)"?', content_disposition, re.I)
        if m:
            return m.group(1).strip().strip('"')
    path = urlparse(url).path
    name = os.path.basename(path)
    name = unquote(name)
    return name if name else 'download.bin'


class DownloadTask:
    """
    单个下载任务。由 GUI / 命令行持有，可独立 start / pause / resume / cancel。
    on_progress 回调签名：callback(task)，任务对象本身携带进度信息。
    """

    def __init__(self, url, save_dir, filename=None, num_threads=4,
                 expected_hash=None, hash_algo='sha256',
                 on_progress=None, chunk_size=64 * 1024):
        self.url = url
        self.save_dir = save_dir
        self.num_threads = max(1, int(num_threads))
        self.expected_hash = expected_hash
        self.hash_algo = hash_algo
        self.on_progress = on_progress
        self.chunk_size = chunk_size

        # 对外可读的状态字段
        self.state = DownloadState.QUEUED
        self.error_msg = ''
        self.total = 0
        self.downloaded = 0
        self.speed = 0.0
        self.eta = 0.0
        self.verified = None  # 哈希校验结果：True / False / None(未校验)

        # 文件名与目标路径
        self.filename = filename or _extract_filename(url)
        self.save_path = os.path.join(save_dir, self.filename)
        self.state_path = self.save_path + '.parts'  # 断点续传状态文件

        # 内部运行态
        self._workers = []
        self._monitor = None
        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._pause.set()  # 默认处于"运行"状态
        self._lock = threading.Lock()
        self._ranges = []          # 每个分块: [start, end, downloaded_offset]
        self._supports_range = False

    # ---------------- 公共控制接口 ----------------
    def start(self):
        if self.state == DownloadState.DOWNLOADING:
            return
        self._cancel.clear()
        self._pause.set()
        self.state = DownloadState.DOWNLOADING
        threading.Thread(target=self._run, daemon=True).start()

    def pause(self):
        if self.state != DownloadState.DOWNLOADING:
            return
        self._pause.clear()
        self.state = DownloadState.PAUSED

    def resume(self):
        if self.state != DownloadState.PAUSED:
            return
        self._pause.set()
        self.state = DownloadState.DOWNLOADING

    def cancel(self, remove_file=True):
        self._cancel.set()
        self._pause.set()
        if self.state not in (DownloadState.COMPLETED, DownloadState.ERROR):
            self.state = DownloadState.CANCELED
        if remove_file:
            try:
                if os.path.exists(self.save_path):
                    os.remove(self.save_path)
                if os.path.exists(self.state_path):
                    os.remove(self.state_path)
            except OSError:
                pass
        self._emit()

    @property
    def progress(self):
        """下载进度百分比 (0-100)。"""
        if self.total <= 0:
            return 0.0
        return min(100.0, self.downloaded / self.total * 100.0)

    # ---------------- 内部实现 ----------------
    def _emit(self):
        if self.on_progress:
            try:
                self.on_progress(self)
            except Exception:
                pass

    def _probe(self):
        """
        探测：文件总大小 + 是否支持 Range 分块。
        返回 (total, supports_range)。

        探测策略（兼容性优先）：
          1) 先尝试 HEAD 拿 Content-Length 与 Accept-Ranges；
          2) 用 Range: bytes=0-0 探测是否"真正"支持分块（返回 206 + Content-Range 才算）；
          3) 兜底：普通 GET 仅取响应头拿 Content-Length，
             即使服务器不支持 Range，也能让进度条正常显示。
        """
        total = None
        supports = False

        # 1) HEAD：拿到大小与 Accept-Ranges（部分服务器不支持 HEAD，忽略即可）
        try:
            hreq = Request(self.url, method='HEAD')
            hresp = urlopen(hreq, timeout=30)
            cl = hresp.headers.get('Content-Length')
            if cl and cl.isdigit():
                total = int(cl)
            if 'bytes' in (hresp.headers.get('Accept-Ranges', '') or ''):
                supports = True
            cd = hresp.headers.get('Content-Disposition')
            if cd and not self.filename:
                self.filename = _extract_filename(self.url, cd)
                self.save_path = os.path.join(self.save_dir, self.filename)
                self.state_path = self.save_path + '.parts'
            hresp.close()
        except (URLError, HTTPError, ValueError):
            pass

        # 2) Range 探测：真正支持分块的服务器返回 206 + Content-Range
        try:
            rreq = Request(self.url)
            rreq.add_header('Range', 'bytes=0-0')
            rresp = urlopen(rreq, timeout=30)
            cr = rresp.headers.get('Content-Range', '')
            if rresp.status == 206 and '/' in cr:
                total = int(cr.split('/')[-1])
                supports = True
            rresp.close()
        except HTTPError as e:
            if e.code == 206:
                cr = e.headers.get('Content-Range', '')
                if '/' in cr:
                    total = int(cr.split('/')[-1])
                supports = True
        except (URLError, ValueError):
            pass

        # 3) 兜底：普通 GET 仅取响应头拿 Content-Length（不读 body）
        if not total or total <= 0:
            try:
                greq = Request(self.url)
                gresp = urlopen(greq, timeout=30)
                cl = gresp.headers.get('Content-Length')
                if cl and cl.isdigit():
                    total = int(cl)
                gresp.close()
            except (URLError, HTTPError, ValueError):
                pass

        return total, supports

    def _resolve_collision(self):
        """
        若目标文件已完整存在（大小==total 且是本任务），说明已完成，直接视为完成。
        否则若存在同名但非本任务产物且无续传状态，则自动改名避免覆盖。
        """
        if not os.path.exists(self.save_path):
            return
        sz = os.path.getsize(self.save_path)
        if self.total > 0 and sz == self.total and not os.path.exists(self.state_path):
            # 已完成：保持，交由调用方判定为完成
            return
        if os.path.exists(self.state_path):
            # 有续传状态：这是本任务的部分文件，保留
            return
        # 同名冲突：自动加 (1)(2)...
        base, ext = os.path.splitext(self.filename)
        i = 1
        while True:
            cand = f"{base}({i}){ext}"
            cand_path = os.path.join(self.save_dir, cand)
            if not os.path.exists(cand_path):
                self.filename = cand
                self.save_path = cand_path
                self.state_path = cand_path + '.parts'
                return
            i += 1

    def _run(self):
        try:
            total, supports = self._probe()
            if not total or total <= 0:
                # 无法获知大小：纯流式下载（不支持续传）
                self._download_stream_unknown()
                return
            self.total = total
            self._resolve_collision()

            # 已完成（目标已完整存在）
            if (os.path.exists(self.save_path)
                    and os.path.getsize(self.save_path) == total
                    and not os.path.exists(self.state_path)):
                self.downloaded = total
                self.state = DownloadState.COMPLETED
                self._verify()
                self._emit()
                return

            self._supports_range = supports
            can_chunk = supports and total > self.chunk_size * self.num_threads
            if can_chunk:
                self._download_chunked(total)
            else:
                self._download_single(total)
        except Exception as e:
            self.state = DownloadState.ERROR
            self.error_msg = str(e) or repr(e)
            self._emit()

    # ----- 多线程分块下载 -----
    def _download_chunked(self, total):
        existing = os.path.getsize(self.save_path) if os.path.exists(self.save_path) else 0
        if existing != total:
            with open(self.save_path, 'wb') as f:
                f.truncate(total)

        n = self.num_threads
        step = total // n
        self._ranges = []
        for i in range(n):
            s = i * step
            e = total - 1 if i == n - 1 else (s + step - 1)
            self._ranges.append([s, e, 0])

        # 断点续传：从状态文件恢复各块已下载偏移
        resumed = self._load_state()
        self.downloaded = sum(r[2] for r in self._ranges)

        self._workers = []
        for i in range(n):
            s, e, off = self._ranges[i]
            if off >= (e - s + 1):
                continue  # 该块已下载完成
            t = threading.Thread(target=self._worker_chunk, args=(i,),
                                daemon=True)
            t.start()
            self._workers.append(t)

        if resumed:
            # 部分块已完成的续传，确保 emit 一次以刷新 UI
            self._emit()
        self._start_monitor()

    def _worker_chunk(self, idx):
        start, end, offset = self._ranges[idx]
        pos = start + offset
        req = Request(self.url)
        req.add_header('Range', f'bytes={pos}-{end}')
        try:
            resp = urlopen(req, timeout=60)
            with open(self.save_path, 'r+b') as fh:
                while pos <= end:
                    if self._cancel.is_set():
                        return
                    if not self._pause.is_set():
                        time.sleep(0.1)
                        continue
                    chunk = resp.read(self.chunk_size)
                    if not chunk:
                        break
                    fh.seek(pos)
                    fh.write(chunk)
                    pos += len(chunk)
                    with self._lock:
                        self._ranges[idx][2] = pos - start
                        self.downloaded += len(chunk)
            resp.close()
        except Exception as e:
            with self._lock:
                if self.state != DownloadState.CANCELED:
                    self.state = DownloadState.ERROR
                    self.error_msg = str(e) or repr(e)

    # ----- 单线程下载（小文件 / 不支持分块但支持续传） -----
    def _download_single(self, total):
        existing = os.path.getsize(self.save_path) if os.path.exists(self.save_path) else 0
        if self._supports_range and existing > 0 and os.path.exists(self.state_path):
            mode = 'ab'
            self.downloaded = existing
        else:
            mode = 'wb'
            # 清掉可能残留的部分文件
            if os.path.exists(self.save_path):
                try:
                    os.remove(self.save_path)
                except OSError:
                    pass
            self.downloaded = 0

        req = Request(self.url)
        if self._supports_range and self.downloaded > 0:
            req.add_header('Range', f'bytes={self.downloaded}-')
        try:
            resp = urlopen(req, timeout=60)
            with open(self.save_path, mode) as fh:
                while True:
                    if self._cancel.is_set():
                        return
                    if not self._pause.is_set():
                        time.sleep(0.1)
                        continue
                    chunk = resp.read(self.chunk_size)
                    if not chunk:
                        break
                    fh.write(chunk)
                    with self._lock:
                        self.downloaded += len(chunk)
            resp.close()
        except Exception as e:
            with self._lock:
                if self.state != DownloadState.CANCELED:
                    self.state = DownloadState.ERROR
                    self.error_msg = str(e) or repr(e)
            return
        if not self._cancel.is_set():
            self.state = DownloadState.COMPLETED
            self._verify()
            self._emit()

    # ----- 未知大小：纯流式单线程 -----
    def _download_stream_unknown(self):
        try:
            resp = urlopen(Request(self.url), timeout=60)
            with open(self.save_path, 'wb') as fh:
                while True:
                    if self._cancel.is_set():
                        return
                    if not self._pause.is_set():
                        time.sleep(0.1)
                        continue
                    chunk = resp.read(self.chunk_size)
                    if not chunk:
                        break
                    fh.write(chunk)
                    with self._lock:
                        self.downloaded += len(chunk)
            resp.close()
        except Exception as e:
            with self._lock:
                if self.state != DownloadState.CANCELED:
                    self.state = DownloadState.ERROR
                    self.error_msg = str(e) or repr(e)
            return
        if not self._cancel.is_set():
            self.total = self.downloaded
            self.state = DownloadState.COMPLETED
            self._verify()
            self._emit()

    # ----- 进度监控（速度 / 剩余时间 / 完成检测） -----
    def _start_monitor(self):
        self._monitor = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor.start()

    def _monitor_loop(self):
        last = self.downloaded
        last_t = time.time()
        while not self._cancel.is_set():
            time.sleep(0.5)
            now = self.downloaded
            t = time.time()
            dt = t - last_t
            if dt > 0:
                self.speed = (now - last) / dt
                self.eta = (self.total - now) / self.speed if (self.speed > 0 and self.total > 0) else 0
            last, last_t = now, t
            self._save_state()
            if self.state == DownloadState.ERROR:
                return
            if self.total > 0 and self.downloaded >= self.total:
                self.speed = 0
                self.eta = 0
                self.state = DownloadState.COMPLETED
                try:
                    if os.path.exists(self.state_path):
                        os.remove(self.state_path)
                except OSError:
                    pass
                self._verify()
                self._emit()
                return
            if self.state == DownloadState.DOWNLOADING:
                self._emit()
        # 被取消
        self.speed = 0

    # ----- 断点续传状态持久化 -----
    def _save_state(self):
        try:
            if not self._ranges:
                return
            offsets = [r[2] for r in self._ranges]
            with open(self.state_path, 'w') as f:
                json.dump({'offsets': offsets}, f)
        except OSError:
            pass

    def _load_state(self):
        try:
            if not os.path.exists(self.state_path):
                return False
            with open(self.state_path) as f:
                data = json.load(f)
            offsets = data.get('offsets', [])
            if len(offsets) != len(self._ranges):
                return False
            for i, off in enumerate(offsets):
                self._ranges[i][2] = off
            return True
        except (OSError, ValueError):
            return False

    # ----- 可选哈希校验 -----
    def _verify(self):
        if not self.expected_hash or not self.save_path:
            self.verified = None
            return
        try:
            h = hashlib.new(self.hash_algo)
            with open(self.save_path, 'rb') as f:
                for block in iter(lambda: f.read(1024 * 1024), b''):
                    h.update(block)
            self.verified = (h.hexdigest().lower() == self.expected_hash.lower())
        except Exception:
            self.verified = False


if __name__ == '__main__':
    # 极简命令行自测：python downloader.py <url> [保存目录] [线程数]
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else ''
    if not u:
        print("用法: python downloader.py <url> [保存目录] [线程数]")
        sys.exit(1)
    d = sys.argv[2] if len(sys.argv) > 2 else '.'
    th = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    os.makedirs(d, exist_ok=True)

    def cb(task):
        print(f"\r[{task.progress:6.2f}%] {human_size(task.downloaded)}/"
              f"{human_size(task.total)} {human_speed(task.speed)} "
              f"ETA {human_time(task.eta)} {task.state.name}",
              end='', flush=True)

    t = DownloadTask(u, d, num_threads=th, on_progress=cb)
    t.start()
    try:
        while t.state not in (DownloadState.COMPLETED, DownloadState.ERROR,
                              DownloadState.CANCELED):
            time.sleep(0.3)
    except KeyboardInterrupt:
        t.cancel()
    print()
    print("最终状态:", t.state.name, "错误:", t.error_msg)
