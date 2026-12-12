# -*- coding: utf-8 -*-
"""任务编排：扫描 → 解密 → 转码。前端只需要调这里。

最小用法：

    from tunefree_backend import Options, Job

    opts = Options(input_dir="~/Music/下载", output_root="~/Music/导出", bitrate="320k")
    job = Job(opts, on_log=print, on_progress=lambda p: ...)
    result = job.run()          # 阻塞；在后台线程里跑就行
    job.cancel()                # 想中断时从别的线程调

进度回调参数是 ``Progress(phase, done, total, current_file)``，
phase 取值 ``"解密"`` / ``"转码"``，与命令行输出的 ``@@PROGRESS`` 一一对应。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from .outputs import ExportIndex, Output
from . import audio, decrypt, id3, verify
from . import meta as meta_mod
from . import tags as tags_mod


class Progress(object):
    __slots__ = ("phase", "done", "total", "current_file")

    def __init__(self, phase, done, total, current_file=""):
        self.phase = phase
        self.done = done
        self.total = total
        self.current_file = current_file

    @property
    def percent(self):
        if not self.total:
            return 0.0
        return min(100.0, 100.0 * self.done / self.total)

    def __repr__(self):
        return "Progress(%s %d/%d %s)" % (self.phase, self.done, self.total, self.current_file)


class FileError(object):
    __slots__ = ("path", "stage", "reason", "message")

    def __init__(self, path, stage, reason, message):
        self.path = path
        self.stage = stage
        self.reason = reason
        self.message = message

    def to_dict(self):
        return {"path": self.path, "stage": self.stage,
                "reason": self.reason, "message": self.message}

    def __repr__(self):
        return "FileError(%s, %s)" % (self.path, self.message)


class Result(object):
    def __init__(self):
        self.files_found = 0
        self.decrypted = 0
        self.decrypt_failed = 0
        self.decrypt_skipped = 0
        self.mp3_ok = 0
        self.mp3_failed = 0
        self.mp3_skipped = 0
        self.cancelled = False
        self.errors = []          # [FileError]
        self.started_at = 0.0
        self.finished_at = 0.0

    @property
    def elapsed(self):
        return (self.finished_at or time.time()) - self.started_at

    @property
    def ok(self):
        if self.cancelled:
            return False
        if self.files_found == 0:
            return False
        return self.decrypted + self.decrypt_skipped > self.mp3_failed

    def to_dict(self):
        return {
            "files_found": self.files_found,
            "decrypted": self.decrypted,
            "decrypt_failed": self.decrypt_failed,
            "decrypt_skipped": self.decrypt_skipped,
            "mp3_ok": self.mp3_ok,
            "mp3_failed": self.mp3_failed,
            "mp3_skipped": self.mp3_skipped,
            "cancelled": self.cancelled,
            "errors": [e.to_dict() for e in self.errors],
            "elapsed": round(self.elapsed, 3),
        }

    def summary(self):
        parts = ["找到 %d 个加密文件" % self.files_found]
        parts.append("解密 %d 成功 / %d 失败 / %d 已存在跳过"
                     % (self.decrypted, self.decrypt_failed, self.decrypt_skipped))
        if self.mp3_ok or self.mp3_failed or self.mp3_skipped:
            parts.append("MP3 %d 生成 / %d 失败 / %d 跳过"
                         % (self.mp3_ok, self.mp3_failed, self.mp3_skipped))
        if self.cancelled:
            parts.append("（已中断）")
        return "；".join(parts)


class Options(object):
    def __init__(self, input_dir=None, output_root=None, flac_dir=None, mp3_dir=None,
                 bitrate="192k", keep_flac=False, no_mp3=False, force=False,
                 jobs=1, ekey=None, verify_output=False, ffmpeg_path=None,
                 auto_ekey=True, authst=None, uin=None, tag_from_filename=True,
                 online_tags=True, write_lrc=False, meta_cache_dir=None,
                 input_files=None, batch_files=None):
        self.input_files = list(dict.fromkeys(input_files)) if input_files is not None else None
        self.batch_files = batch_files
        self.input_dir = os.path.abspath(os.path.expanduser(input_dir or os.getcwd()))
        root = os.path.abspath(os.path.expanduser(output_root or os.path.join(self.input_dir, "output")))
        self.output_root = root
        self.flac_dir = os.path.abspath(os.path.expanduser(flac_dir)) if flac_dir else os.path.join(root, "flac")
        self.mp3_dir = os.path.abspath(os.path.expanduser(mp3_dir)) if mp3_dir else os.path.join(root, "mp3")
        self.bitrate = normalize_bitrate(bitrate)
        self.keep_flac = bool(keep_flac)
        self.no_mp3 = bool(no_mp3)
        self.force = bool(force)
        self.jobs = max(1, int(jobs or 1))
        self.ekey = ekey
        self.auto_ekey = bool(auto_ekey)
        self.authst = authst
        self.uin = uin
        self.tag_from_filename = bool(tag_from_filename)
        self.online_tags = bool(online_tags)      # 联网补全：封面 / 专辑 / 年份 / 歌词
        self.write_lrc = bool(write_lrc)          # 另存一份 .lrc 同步歌词
        self.meta_cache_dir = meta_cache_dir
        self.verify_output = bool(verify_output)
        self.ffmpeg_path = ffmpeg_path


def normalize_bitrate(value):
    """只接受 128k / 320k 这种写法；越界就夹回合理区间。"""
    text = (value or "192k").strip().lower()
    if not text.endswith("k") or not text[:-1].isdigit():
        return "192k"
    kbps = int(text[:-1])
    if kbps > 320:
        return "320k"
    if kbps < 32:
        return "192k"
    return "%dk" % kbps


def scan_inputs(root):
    """递归找所有受支持的加密文件，按路径排序（结果稳定，方便断点续跑）。"""
    return decrypt.scan(root)


def _memory_pressure():
    if sys.platform == "darwin":
        try:
            return int(subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                stderr=subprocess.DEVNULL, timeout=0.5))
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return 1


def _worker_limit(current, maximum):
    """只限制新提交的任务，压力恢复后逐个增加，始终尊重用户设置的上限。"""
    pressure = _memory_pressure()
    if pressure >= 4:
        return 1
    cores = os.cpu_count() or 1
    try:
        load = os.getloadavg()[0] / cores
    except (AttributeError, OSError):
        load = 0
    if pressure >= 2 or load >= 1.5:
        return min(current, max(1, maximum // 2))
    if load <= 1:
        return min(maximum, current + 1)
    return current


@dataclass(frozen=True)
class _Prepared:
    target: Output
    path: str
    generated: bool
    mp3_ready: bool
    original_signature: str
    mp3_signature: str
    hints: tuple = (None, None)


class Job(object):
    def __init__(self, options, on_log=None, on_progress=None, on_file=None):
        self.options = options
        self.on_log = on_log or (lambda level, message: None)
        self.on_progress = on_progress or (lambda progress: None)
        self.on_file = on_file or (lambda event: None)
        self._cancel = False
        self.result = Result()
        self._meta = None

    # ---------------------------------------------------------- 控制 ----
    def cancel(self):
        self._cancel = True

    def log(self, message, level="info"):
        self.on_log(level, message)

    # ------------------------------------------------------------ 主流程 ----
    def run(self):
        opts = self.options
        result = self.result
        result.started_at = time.time()

        if opts.input_files is None and not os.path.isdir(opts.input_dir):
            self.log("输入目录不存在：%s" % opts.input_dir, "error")
            result.finished_at = time.time()
            return result

        os.makedirs(opts.flac_dir, exist_ok=True)
        os.makedirs(opts.mp3_dir, exist_ok=True)

        self.log("输入目录：%s" % opts.input_dir)
        self.log("FLAC 输出：%s" % opts.flac_dir)
        self.log("MP3 输出：%s" % opts.mp3_dir)

        files = opts.input_files if opts.input_files is not None else scan_inputs(opts.input_dir)
        result.files_found = len(files)
        if not files:
            self.log("没有找到 .mflac / .mgg（或 .qmcflac 等）加密文件", "warning")
            result.finished_at = time.time()
            return result

        self.log("找到 %d 个文件，开始转换…" % len(files))
        self._ffmpeg = opts.ffmpeg_path or audio.find_ffmpeg()
        if opts.online_tags:
            self._meta = meta_mod.Client(cache_dir=opts.meta_cache_dir, log=self.on_log)
        self._online_hits = self._online_misses = 0
        self._count_lock = threading.Lock()
        self._completed = 0
        self._last_total = 0
        self._index = ExportIndex(opts, self.log)
        try:
            destinations = self._index.plan(files)
            # 临时文件和正式输出在同一个卷。只清理本次任务自己的文件。
            with tempfile.TemporaryDirectory(prefix=".tunefree-", dir=opts.flac_dir) as originals, \
                 tempfile.TemporaryDirectory(prefix=".tunefree-", dir=opts.mp3_dir) as encoded, \
                 ThreadPoolExecutor(max_workers=opts.jobs) as pool:
                self._pipeline(files, destinations, originals, encoded, pool)
        finally:
            self._index.close()
            result.finished_at = time.time()
        result.cancelled = self._cancel
        if self._cancel:
            self.log("已中断", "warning")
        if self._meta is not None:
            self.log("标签：%d 首联网补全，%d 首只用本地标签" % (self._online_hits, self._online_misses))
        return result

    def _pipeline(self, files, destinations, originals, encoded, pool):
        pending = set()
        maximum = min(self.options.jobs, len(files))
        limit = maximum
        next_check = time.monotonic() + 5
        for i, src in enumerate(files, 1):
            # 至多 jobs 个正在转码的文件，另允许一个正在解密或等待的文件。
            if self._cancel:
                break
            target = destinations[src]
            self.on_file({"event": "decrypt-start", "input": src})
            try:
                work = self._prepare(target, originals, encoded)
            except Exception as exc:
                reason = getattr(exc, "reason", "unexpected")
                self.result.decrypt_failed += 1
                self._error(src, "decrypt", reason, str(exc))
                work = None
            self.on_progress(Progress("解密", i, len(files), os.path.basename(src)))
            if work is None:
                continue
            if maximum > 1 and time.monotonic() >= next_check:
                updated = _worker_limit(limit, maximum)
                if updated != limit:
                    self.log("根据系统负载调整并行转码数：%d → %d" % (limit, updated))
                    limit = updated
                next_check = time.monotonic() + 5
            while len(pending) >= limit and not self._cancel:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    future.result()
            if self._cancel:
                break
            pending.add(pool.submit(self._finish_one, work, encoded))
        for future in pending:
            future.result()
        # 最后一首可能在前面所有转码结束后才解密失败，此时修正转码总数。
        if not self._cancel and self._completed and self._completed != self._last_total:
            self.on_progress(Progress("转码", self._completed, self._completed))

    def _error(self, path, stage, reason, message):
        with self._count_lock:
            self.result.errors.append(FileError(path, stage, reason, message))
        self.log("%s失败：%s — %s" % ("解密" if stage == "decrypt" else "转码",
                                     os.path.basename(path), message), "error")
        self.on_file({"event": stage + "-fail", "input": path,
                      "reason": reason, "message": message})

    def _prepare(self, target, originals, encoded):
        opts = self.options
        src = target.source
        dst = target.original
        name = os.path.basename(dst)
        original_sig, mp3_sig = self._index.signatures(target)
        mp3_ready = target.encode and self._index.reusable(target.mp3, src, mp3_sig)
        if mp3_ready and not target.keep:
            # 不读取密钥，也不触碰上次用户选择保留的 FLAC/OGG。
            self.result.decrypt_skipped += 1
            self.on_file({"event": "decrypt-skip", "input": src, "output": dst})
            return _Prepared(target, dst, False, True, original_sig, mp3_sig)

        hints = (None, None)
        existing = self._index.reusable(dst, src, original_sig)
        if existing:
            path = dst
            self.result.decrypt_skipped += 1
            if opts.online_tags and target.encode and not mp3_ready:
                try:
                    found = decrypt.probe(src)
                    hints = (found.get("song_id"), found.get("mid"))
                except Exception:
                    pass
            self.on_file({"event": "decrypt-skip", "input": src, "output": dst})
        else:
            if target.direct:
                path = os.path.join(encoded, name)
            else:
                path = os.path.join(originals, str(self.result.decrypted) + os.path.splitext(name)[1])
            info = decrypt.decrypt_file(src, path, ekey=opts.ekey, overwrite=True,
                                        auto_ekey=opts.auto_ekey, authst=opts.authst, uin=opts.uin)
            if opts.verify_output or target.direct:
                check = verify.verify_file(path, check_crc=opts.verify_output)
                if not check["ok"] or check["container"] != info["format"]:
                    os.unlink(path)
                    raise decrypt.DecryptError(check.get("detail") or "音频格式不符", "bad-container")
            self.result.decrypted += 1
            hints = (info.get("song_id"), info.get("mid"))
            info["output"] = dst
            self.log("解密成功：%s → %s" % (os.path.basename(src), name))
            self.on_file({"event": "decrypt-ok", "input": src, "output": dst, "info": info})
        return _Prepared(target, path, not existing, mp3_ready, original_sig, mp3_sig, hints)

    def _finish_one(self, work, encoded):
        target = work.target
        dst = target.original
        self.on_file({"event": "transcode-start", "input": dst})
        try:
            status = self._export(work, encoded)
        except Exception as exc:
            status = "fail"
            self._error(dst, "transcode", getattr(exc, "reason", "ffmpeg"), str(exc))
        else:
            event = {"event": "transcode-ok" if status == "ok" else "transcode-skip",
                     "input": dst, "output": target.final}
            if status == "lossless":
                event["reason"] = "no-mp3"
            self.on_file(event)
        finally:
            if work.generated and os.path.exists(work.path):
                os.unlink(work.path)
        with self._count_lock:
            if status == "ok":
                self.result.mp3_ok += 1
            elif status == "skip" and (target.encode or target.direct):
                self.result.mp3_skipped += 1
            elif status == "fail":
                self.result.mp3_failed += 1
            self._completed += 1
            self._last_total = self.result.files_found - self.result.decrypt_failed
            self.on_progress(Progress("转码", self._completed, self._last_total, os.path.basename(dst)))

    def _export(self, work, encoded):
        target, path = work.target, work.path
        opts = self.options
        dst = target.original
        if target.direct:
            # QMC0 / QMC3 本身就是 MP3，无需二次有损编码。
            if not work.generated:
                return "skip"
            self._index.publish(path, dst, target.source, work.original_signature)
            return "ok"

        make_mp3 = target.encode and not work.mp3_ready
        if not make_mp3 and not work.generated:
            return "skip"
        tagset = self._tags_for(work)
        if target.keep and work.generated:
            if dst.lower().endswith(".flac"):
                self._apply_flac(path, tagset, self._ffmpeg)
                check = verify.verify_file(path)
                if not check["ok"]:
                    raise decrypt.DecryptError(check["detail"], "bad-container")
            self._index.publish(path, dst, target.source, work.original_signature)
            path = dst
            if opts.write_lrc and not target.encode:
                self._write_lrc(dst, tagset)
        if not make_mp3:
            return "skip" if work.mp3_ready else "lossless"

        if not self._ffmpeg:
            raise audio.FFmpegMissing("没有找到 ffmpeg，无法生成 MP3")
        mp3 = target.mp3
        tmp = os.path.join(encoded, os.path.basename(mp3))
        try:
            ok, message = audio.transcode_to_mp3(path, tmp, self._ffmpeg, opts.bitrate,
                                                 metadata=tagset["tags"], cover=tagset["cover"])
            if not ok:
                raise RuntimeError(message)
            if tagset["lyrics"]:
                try:
                    id3.add_lyrics(tmp, meta_mod.lrc_to_text(tagset["lyrics"]))
                except (id3.ID3Error, OSError) as exc:
                    self.log("写歌词失败：%s — %s" % (os.path.basename(mp3), exc), "warning")
            check = verify.verify_file(tmp)
            if not check["ok"] or check["container"] != "mp3":
                raise decrypt.DecryptError(check["detail"] or "MP3 校验失败", "bad-mp3")
            self._index.publish(tmp, mp3, target.source, work.mp3_signature)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        if opts.write_lrc:
            self._write_lrc(mp3, tagset)
        self.log("转码成功：%s" % os.path.basename(mp3))
        return "ok"

    # ------------------------------------------------------------ 标签 ----
    def _tags_for(self, work):
        """算出这首歌最终要写的标签：联网结果（对得上才用）> 源文件标签 > 文件名。"""
        opts = self.options
        name = os.path.basename(work.target.source)
        source = tags_mod.read_source(work.path)
        base = dict(source.tags)
        if opts.tag_from_filename:
            base = audio.merge_tags(base, name)
        lyrics = base.pop("lyrics", "")
        base.pop("comment", None)
        found = None
        cover = None
        if self._meta is not None and self._meta.available:
            song_id, mid = work.hints
            hints = meta_mod.Hints(song_id=song_id, song_mid=mid, title=base.get("title"),
                                   artist=base.get("artist"), duration=source.duration)
            try:
                found = self._meta.resolve(hints)
            except Exception as exc:  # 联网只是锦上添花，任何异常都不能拖垮转码
                self.log("联网查标签出错（%s）：%s" % (name, exc), "warning")
                found = None
            with self._count_lock:
                if found is not None:
                    self._online_hits += 1
                else:
                    self._online_misses += 1
        final = dict(base)
        if found is not None:
            final.update(found.to_tags())
            lyrics = found.lyrics or lyrics
            try:
                cover = self._meta.cover(found.album_mid)
            except Exception:
                cover = None
        tagset = {"tags": final, "cover": cover, "lyrics": lyrics, "online": found is not None}
        event = {"event": "tags", "input": work.target.original, "online": found is not None,
                 "title": final.get("title", ""), "artist": final.get("artist", ""),
                 "album": final.get("album", ""), "year": final.get("date", "")[:4],
                 "cover": cover or "", "lyrics": bool(lyrics)}
        self.on_file(event)
        if found is not None:
            self.log("标签：%s - %s《%s》%s（联网）%s%s" % (
                final.get("artist", ""), final.get("title", ""), final.get("album", ""),
                final.get("date", "")[:4], "，封面" if cover else "", "，歌词" if lyrics else ""))
        return tagset


    def _apply_flac(self, path, tagset, ffmpeg_path):
        if not ffmpeg_path:
            self.log("未找到 ffmpeg，保留 FLAC 原有标签", "warning")
            return
        ok, message = audio.retag_flac(path, ffmpeg_path, tagset["tags"], tagset["cover"], tagset["lyrics"])
        if not ok:
            self.log("%s：%s" % (os.path.basename(path), message), "warning")


    def _write_lrc(self, audio_path, tagset):
        lyrics = tagset.get("lyrics") or ""
        if "[" not in lyrics:      # 没有时间戳的纯文本歌词就不另存了
            return
        lrc = os.path.splitext(audio_path)[0] + ".lrc"
        try:
            with open(lrc, "w", encoding="utf-8") as fh:
                fh.write(lyrics.rstrip() + "\n")
        except OSError as exc:
            self.log("写 .lrc 失败：%s" % exc, "warning")


def run(options, on_log=None, on_progress=None, on_file=None):
    """一行跑完整流程。"""
    return Job(options, on_log=on_log, on_progress=on_progress, on_file=on_file).run()
