"""整批预分配文件名；用可丢弃的本地索引识别已经导出的歌曲。"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass

from . import decrypt, verify


def _key(path):
    # 索引中不保存源路径、歌名或账号信息。
    return hashlib.sha256(os.fsencode(os.path.abspath(path))).digest()


def _target_key(path):
    # 与同批文件名分配保持一致，在默认不区分大小写的 macOS 卷上也能跨批次识别。
    return _key(unicodedata.normalize("NFC", path).casefold())


def _stamp(path):
    st = os.stat(path)
    return "%d:%d" % (st.st_size, st.st_mtime_ns)


@dataclass(frozen=True)
class Output:
    source: str
    original: str
    mp3: str
    keep: bool
    encode: bool
    direct: bool

    @property
    def final(self):
        return self.mp3 if self.encode or self.direct else self.original


class ExportIndex:
    """写入失败只影响下次增量判断，不阻止导出。"""

    def __init__(self, opts, log):
        self.opts = opts
        self.log = log
        self.lock = threading.Lock()
        self.db = None
        try:
            self.db = sqlite3.connect(os.path.join(opts.output_root, ".tunefree.sqlite3"),
                                      timeout=0.5, check_same_thread=False, isolation_level=None)
            self.db.execute("CREATE TABLE IF NOT EXISTS exports (target BLOB PRIMARY KEY, "
                            "source BLOB, signature TEXT, output_stamp TEXT)")
        except sqlite3.Error as exc:
            self._disable(exc)

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def _disable(self, exc):
        self.close()
        self.log("无法使用导出索引，将按已有文件校验：%s" % exc, "warning")

    def _get(self, path):
        with self.lock:
            if self.db is not None:
                try:
                    return self.db.execute("SELECT source, signature, output_stamp FROM exports "
                                           "WHERE target=?", (_target_key(path),)).fetchone()
                except sqlite3.Error as exc:
                    self._disable(exc)
        return None

    def plan(self, files):
        used = set()
        next_number = {}
        destinations = {}
        opts = self.opts
        for src in dict.fromkeys([*(opts.batch_files or ()), *files]):
            ext = decrypt.output_extension(src) or "bin"
            direct = ext == "mp3"
            encode = not direct and (ext == "ogg" or not opts.no_mp3)
            keep = not direct and (not encode or (opts.keep_flac and not opts.no_mp3))
            stem = os.path.splitext(os.path.basename(src))[0]
            base = unicodedata.normalize("NFC", stem).casefold()
            number = next_number.get(base, 1)
            while True:
                suffix = "" if number == 1 else " (%d)" % number
                name = stem + suffix
                key = base + suffix
                mp3 = os.path.join(opts.mp3_dir, name + ".mp3")
                original = mp3 if direct else os.path.join(opts.flac_dir, name + "." + ext)
                # 另一批次中已经属于其他源文件的路径也需避开。
                if key not in used and not any(
                    self._owned_by_other(path, src) for path in {original, mp3}
                ):
                    break
                number += 1
            next_number[base] = number + 1
            used.add(key)
            destinations[src] = Output(src, original, mp3, keep, encode, direct)
        return destinations

    def _owned_by_other(self, path, src):
        if not os.path.exists(path):
            return False
        record = self._get(path)
        return record is not None and record[0] != _key(src)

    def signatures(self, target):
        opts = self.opts
        settings = [opts.tag_from_filename, opts.online_tags, opts.write_lrc]
        original = _stamp(target.source) + repr(settings)
        return original, original + opts.bitrate

    def reusable(self, path, src, signature):
        if self.opts.force or not os.path.isfile(path):
            return False
        record = self._get(path)
        if record and record != (_key(src), signature, _stamp(path)):
            return False
        # 旧版本没有索引，也必须通过容器检查，不能仅靠文件存在判断成功。
        check = verify.verify_file(path, check_crc=self.opts.verify_output)
        return check["ok"] and check["container"] == os.path.splitext(path)[1][1:]

    def publish(self, tmp, path, src, signature):
        os.replace(tmp, path)
        with self.lock:
            if self.db is not None:
                try:
                    self.db.execute("INSERT OR REPLACE INTO exports VALUES (?, ?, ?, ?)",
                                    (_target_key(path), _key(src), signature, _stamp(path)))
                except (sqlite3.Error, OSError) as exc:
                    self._disable(exc)
