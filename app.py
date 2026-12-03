import os
import re
import sys
import shutil
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

APP_TITLE = "B站视频下载器（MP4）"

try:
    import yt_dlp
    from yt_dlp.version import __version__ as YTDLP_VERSION
except ImportError:
    # 只有源码直跑且未安装 yt-dlp 时才会走到这里；打包版一定带着模块。
    yt_dlp = None
    YTDLP_VERSION = None


def bundled_dir():
    # PyInstaller 解包目录；未打包运行时返回 None。
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return None


def find_bundled(name):
    # 先找打包进 EXE 的二进制，再找 EXE 所在目录。
    folders = []
    base = bundled_dir()
    if base:
        folders.append(base)
    if getattr(sys, "frozen", False):
        folders.append(os.path.dirname(os.path.abspath(sys.executable)))
    for folder in folders:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return None


def ffmpeg_location():
    # 打包内的 FFmpeg 目录，告诉 yt-dlp 去哪找 ffmpeg。
    bundled = find_bundled("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if bundled:
        return os.path.dirname(bundled)
    return None


class YdlLogger:
    """把 yt-dlp 的日志转发到界面日志框。"""

    def __init__(self, emit):
        self.emit = emit

    def debug(self, msg):
        # [debug] 级别的输出非常碎，丢掉。
        if not msg.startswith("[debug]"):
            self.emit(msg)

    def info(self, msg):
        self.emit(msg)

    def warning(self, msg):
        self.emit("警告：" + msg)

    def error(self, msg):
        self.emit("错误：" + msg)


class DownloaderApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("720x560")
        self.root.minsize(650, 500)
        self.downloading = False
        self.format_logged = False
        self.output_dir = os.path.join(
            os.path.expanduser("~"), "Videos", "Bilibili")
        os.makedirs(self.output_dir, exist_ok=True)

        self.url_var = tk.StringVar()
        self.quality_var = tk.StringVar(value="1080P（优先，自动回退）")
        self.path_var = tk.StringVar(value=self.output_dir)
        self.status_var = tk.StringVar(value="就绪")
        self.progress_var = tk.DoubleVar(value=0)

        self.build_ui()
        self.check_tools()

    def build_ui(self):
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="B站视频一键下载器", font=(
            "Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        ttk.Label(outer, text="下载你拥有或已获授权保存的视频；可用清晰度受视频及账号权限限制。",
                  foreground="#555").pack(anchor="w", pady=(3, 16))

        ttk.Label(outer, text="视频链接").pack(anchor="w")
        url_row = ttk.Frame(outer)
        url_row.pack(fill="x", pady=(5, 14))
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(url_row, text="粘贴", command=self.paste_url).pack(
            side="left", padx=(8, 0))

        settings = ttk.Frame(outer)
        settings.pack(fill="x", pady=(0, 14))
        left = ttk.Frame(settings)
        left.pack(side="left", fill="x", expand=True)
        right = ttk.Frame(settings)
        right.pack(side="left", fill="x", expand=True, padx=(18, 0))

        ttk.Label(left, text="清晰度").pack(anchor="w")
        self.quality_combo = ttk.Combobox(
            left, textvariable=self.quality_var, state="readonly",
            values=["最佳画质（自动选择）", "1080P（优先，自动回退）",
                    "720P（优先，自动回退）", "480P（优先，自动回退）"])
        self.quality_combo.pack(fill="x", pady=(5, 0))

        ttk.Label(right, text="保存目录").pack(anchor="w")
        path_row = ttk.Frame(right)
        path_row.pack(fill="x", pady=(5, 0))
        ttk.Entry(path_row, textvariable=self.path_var, state="readonly").pack(
            side="left", fill="x", expand=True)
        ttk.Button(path_row, text="浏览…", command=self.choose_folder).pack(
            side="left", padx=(6, 0))

        self.download_btn = ttk.Button(
            outer, text="开始下载 MP4", command=self.start_download)
        self.download_btn.pack(fill="x", ipady=7, pady=(2, 12))

        progress_row = ttk.Frame(outer)
        progress_row.pack(fill="x")
        ttk.Label(progress_row, textvariable=self.status_var).pack(side="left")
        self.percent_label = ttk.Label(progress_row, text="0%")
        self.percent_label.pack(side="right")
        self.progress = ttk.Progressbar(
            outer, variable=self.progress_var, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=(6, 12))

        ttk.Label(outer, text="运行日志").pack(anchor="w")
        self.log = ScrolledText(outer, height=12, wrap="word", font=(
            "Consolas", 9), state="disabled")
        self.log.pack(fill="both", expand=True, pady=(5, 0))

        bottom = ttk.Frame(outer)
        bottom.pack(fill="x", pady=(10, 0))
        ttk.Button(bottom, text="打开保存目录",
                   command=self.open_folder).pack(side="left")
        ttk.Button(bottom, text="检查依赖", command=self.check_tools).pack(
            side="left", padx=8)
        ttk.Label(bottom, text="内置 yt-dlp 与 FFmpeg；可用清晰度受视频与账号权限限制。",
                  foreground="#666").pack(side="right")

    def log_line(self, message):
        self.log.configure(state="normal")
        self.log.insert("end", message.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def paste_url(self):
        try:
            self.url_var.set(self.root.clipboard_get().strip())
        except tk.TclError:
            messagebox.showinfo("提示", "剪贴板里没有可读取的文本。")

    def choose_folder(self):
        folder = filedialog.askdirectory(
            initialdir=self.path_var.get() or self.output_dir)
        if folder:
            self.path_var.set(folder)

    def open_folder(self):
        folder = self.path_var.get()
        os.makedirs(folder, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(folder)
        else:
            subprocess.Popen(["xdg-open", folder])

    def check_tools(self):
        if yt_dlp is None:
            self.status_var.set("缺少 yt-dlp 模块，请重新获取完整程序")
            self.log_line("yt-dlp 模块缺失：打包版不应出现；源码直跑请先 pip install yt-dlp。")
        else:
            self.status_var.set("yt-dlp 已就绪：" + YTDLP_VERSION)
            self.log_line("yt-dlp 版本：" + YTDLP_VERSION)

        ffmpeg = find_bundled("ffmpeg.exe" if os.name ==
                              "nt" else "ffmpeg") or shutil.which("ffmpeg")
        self.log_line(
            "FFmpeg：" + (ffmpeg if ffmpeg else "未找到；部分视频可能无法合并为 MP4"))

    def quality_options(self):
        # 返回 (format, format_sort)：先卡清晰度，再优先 H.264，兼容性最好。
        q = self.quality_var.get()
        if q.startswith("1080"):
            return "bv*+ba/b", ["res:1080", "vcodec:h264"]
        if q.startswith("720"):
            return "bv*+ba/b", ["res:720", "vcodec:h264"]
        if q.startswith("480"):
            return "bv*+ba/b", ["res:480", "vcodec:h264"]
        return "bv*+ba/b", ["vcodec:h264"]

    def start_download(self):
        if self.downloading:
            return
        if yt_dlp is None:
            messagebox.showerror(
                "缺少依赖", "内置的 yt-dlp 模块不可用，请重新获取完整程序。")
            return
        url = self.url_var.get().strip()
        if not url or not re.match(r"^https?://", url, re.I):
            messagebox.showwarning(
                "链接不正确", "请粘贴完整的视频网页链接（以 http:// 或 https:// 开头）。")
            return
        folder = self.path_var.get().strip()
        if not folder:
            messagebox.showwarning("缺少保存目录", "请选择保存目录。")
            return
        os.makedirs(folder, exist_ok=True)

        self.downloading = True
        self.format_logged = False
        self.download_btn.configure(state="disabled")
        self.progress_var.set(0)
        self.percent_label.configure(text="0%")
        self.status_var.set("正在准备下载…")
        self.log_line("\n开始：" + url)

        thread = threading.Thread(
            target=self.download_worker, args=(url, folder), daemon=True)
        thread.start()

    def ui(self, func, *args):
        # 工作线程更新界面统一走这里，避免 tkinter 跨线程直接操作控件。
        self.root.after(0, func, *args)

    def ui_log(self, message):
        self.ui(self.log_line, message)

    def build_ydl_opts(self, folder):
        fmt, sort = self.quality_options()
        opts = {
            "paths": {"home": folder},
            "outtmpl": "%(title).180B [%(id)s].%(ext)s",
            "format": fmt,
            "merge_output_format": "mp4",
            "logger": YdlLogger(self.ui_log),
            "progress_hooks": [self.progress_hook],
            "quiet": True,
            "noprogress": True,
        }
        if sort:
            opts["format_sort"] = sort
        ffmpeg_dir = ffmpeg_location()
        if ffmpeg_dir:
            opts["ffmpeg_location"] = ffmpeg_dir
        return opts

    def log_selected_format(self, info):
        # 把最终选中的流打成一行日志，方便判断是不是 AV1 这类兼容性差的编码。
        formats = info.get("requested_formats") or [info]
        parts = []
        has_av1 = False
        for fmt in formats:
            vcodec = fmt.get("vcodec") or ""
            acodec = fmt.get("acodec") or ""
            codec = vcodec if vcodec not in ("", "none") else acodec
            if codec.startswith("av01"):
                has_av1 = True
            resolution = fmt.get("resolution") or ""
            parts.append(" ".join(
                x for x in (str(fmt.get("format_id") or ""), codec, resolution) if x))
        self.ui_log("选中格式：" + " | ".join(parts))
        if has_av1:
            self.ui_log("提示：该流为 AV1 编码，部分 Windows 播放器需安装 AV1 视频扩展。")

    def progress_hook(self, data):
        status = data.get("status")
        if status == "downloading":
            if not self.format_logged:
                self.format_logged = True
                self.log_selected_format(data.get("info_dict") or {})
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes") or 0
            if total:
                self.ui(self.update_progress,
                        min(99.0, done * 100.0 / total), "正在下载…")
            else:
                self.ui(self.set_status, "正在下载…")
        elif status == "finished":
            self.ui(self.update_progress, 99, "正在合并音视频…")

    def download_worker(self, url, folder):
        # Do not attempt to bypass paywalls, DRM, access controls, or platform restrictions.
        try:
            self.ui(self.log_line, "开始处理：" + url)
            with yt_dlp.YoutubeDL(self.build_ydl_opts(folder)) as ydl:
                code = ydl.download([url])
            if code == 0:
                self.ui(self.update_progress, 100, "下载完成")
                self.ui(messagebox.showinfo, "下载完成",
                        "视频已保存到：\n" + folder)
            else:
                self.ui(self.set_status, "下载失败（请查看日志）")
                self.ui(messagebox.showerror, "下载失败",
                        "下载未成功。请查看运行日志；可能是视频权限、网络或依赖问题。")
        except Exception as exc:
            self.ui(self.log_line, "错误：" + str(exc))
            self.ui(self.set_status, "下载失败（请查看日志）")
            self.ui(messagebox.showerror, "下载失败",
                    "下载未成功。请查看运行日志；可能是视频权限、网络或依赖问题。")
        finally:
            self.downloading = False
            self.ui(lambda: self.download_btn.configure(state="normal"))

    def update_progress(self, pct, status):
        self.progress_var.set(pct)
        self.percent_label.configure(text=f"{pct:.1f}%")
        self.status_var.set(status)

    def set_status(self, status):
        self.status_var.set(status)


if __name__ == "__main__":
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    app = DownloaderApp(root)
    root.mainloop()
