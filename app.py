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

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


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


def find_ytdlp():
    # 打包后绝不回退到 sys.executable：那会把本程序当成 yt-dlp 再次启动，造成窗口无限弹出。
    bundled = find_bundled("yt-dlp.exe" if os.name == "nt" else "yt-dlp")
    if bundled:
        return [bundled]
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    if getattr(sys, "frozen", False):
        return None
    # Support Python module installation when the Scripts folder is not on PATH.
    return [sys.executable, "-m", "yt_dlp"]


def command_prefix():
    return find_ytdlp() or []


def ffmpeg_location():
    # 打包内的 FFmpeg 目录，供 yt-dlp 的 --ffmpeg-location 使用。
    bundled = find_bundled("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if bundled:
        return os.path.dirname(bundled)
    return None


class DownloaderApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("720x560")
        self.root.minsize(650, 500)
        self.downloading = False
        self.proc = None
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
        ttk.Label(bottom, text="需要 yt-dlp；合并独立音视频流通常需要 FFmpeg。",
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
        prefix = find_ytdlp()
        if not prefix:
            self.status_var.set("未检测到 yt-dlp，请确认程序目录中有 yt-dlp.exe")
            self.log_line("未找到 yt-dlp：请确认 yt-dlp.exe 与程序位于同一目录。")
        else:
            try:
                result = subprocess.run(prefix + ["--version"], capture_output=True, text=True,
                                        timeout=15, creationflags=NO_WINDOW)
                if result.returncode == 0:
                    self.status_var.set("yt-dlp 已就绪：" + result.stdout.strip())
                    self.log_line("yt-dlp 版本：" + result.stdout.strip())
                else:
                    self.status_var.set("yt-dlp 运行失败，请查看日志")
                    self.log_line("yt-dlp 检查失败：" +
                                  (result.stderr or result.stdout).strip())
            except Exception as exc:
                self.status_var.set("依赖检查失败")
                self.log_line("检查失败：" + str(exc))

        ffmpeg = find_bundled("ffmpeg.exe" if os.name ==
                              "nt" else "ffmpeg") or shutil.which("ffmpeg")
        self.log_line(
            "FFmpeg：" + (ffmpeg if ffmpeg else "未找到；部分视频可能无法合并为 MP4"))

    def quality_args(self):
        q = self.quality_var.get()
        if q.startswith("1080"):
            return ["-S", "res:1080", "-f", "bv*+ba/b"]
        if q.startswith("720"):
            return ["-S", "res:720", "-f", "bv*+ba/b"]
        if q.startswith("480"):
            return ["-S", "res:480", "-f", "bv*+ba/b"]
        return ["-f", "bv*+ba/b"]

    def start_download(self):
        if self.downloading:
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
        self.download_btn.configure(state="disabled")
        self.progress_var.set(0)
        self.percent_label.configure(text="0%")
        self.status_var.set("正在准备下载…")
        self.log_line("\n开始：" + url)

        thread = threading.Thread(
            target=self.download_worker, args=(url, folder), daemon=True)
        thread.start()

    def download_worker(self, url, folder):
        ffmpeg_dir = ffmpeg_location()
        cmd = command_prefix() + [
            "--newline", "--no-warnings",
            "-P", folder,
            "-o", "%(title).180B [%(id)s].%(ext)s",
            "-t", "mp4",
        ] + (["--ffmpeg-location", ffmpeg_dir] if ffmpeg_dir else []) + self.quality_args() + [url]

        # Do not attempt to bypass paywalls, DRM, access controls, or platform restrictions.
        try:
            self.root.after(0, self.log_line, "执行命令：" +
                            subprocess.list2cmdline(cmd))
            creationflags = NO_WINDOW
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                bufsize=1, creationflags=creationflags
            )
            for line in self.proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                self.root.after(0, self.log_line, line)
                match = re.search(r"\[download\]\s+([0-9.]+)%", line)
                if match:
                    pct = min(100.0, float(match.group(1)))
                    self.root.after(0, self.update_progress, pct, "正在下载…")
                elif "Merging formats" in line or "正在合并" in line:
                    self.root.after(0, self.update_progress, 99, "正在合并音视频…")
            code = self.proc.wait()
            if code == 0:
                self.root.after(0, self.update_progress, 100, "下载完成")
                self.root.after(0, messagebox.showinfo,
                                "下载完成", "视频已保存到：\n" + folder)
            else:
                self.root.after(0, self.set_status, "下载失败（请查看日志）")
                self.root.after(0, messagebox.showerror, "下载失败",
                                "下载未成功。请查看运行日志；可能是视频权限、网络或依赖问题。")
        except FileNotFoundError:
            self.root.after(0, messagebox.showerror, "找不到 yt-dlp",
                            "请确认 yt-dlp.exe 与程序位于同一目录，或先安装 yt-dlp 后重新打开本程序。")
            self.root.after(0, self.set_status, "缺少 yt-dlp")
        except Exception as exc:
            self.root.after(0, self.log_line, "错误：" + str(exc))
            self.root.after(0, self.set_status, "发生错误")
        finally:
            self.proc = None
            self.downloading = False
            self.root.after(
                0, lambda: self.download_btn.configure(state="normal"))

    def update_progress(self, pct, status):
        self.progress_var.set(pct)
        self.percent_label.configure(text=f"{pct:.1f}%")
        self.status_var.set(status)

    def set_status(self, status):
        self.status_var.set(status)


if __name__ == "__main__":
    # 防御：旧版本可能把自己当成 yt-dlp 再次启动，这里直接退出，避免窗口无限弹出。
    if getattr(sys, "frozen", False) and any(a in ("-m", "yt_dlp") for a in sys.argv[1:]):
        sys.exit(0)
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    app = DownloaderApp(root)
    root.mainloop()
