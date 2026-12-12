# -*- coding: utf-8 -*-
"""流水线测试：真 FLAC（ffmpeg 生成）→ 加密成 .mflac → Job 跑完整流程 → 校验 MP3。

覆盖：解密、转码、跳过已存在、--keep-flac、--no-mp3、--force、取消、进度回调。
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tunefree_backend import Options, audio, job, qmc2, selftest, verify  # noqa: E402

FFMPEG = audio.find_ffmpeg()


def make_flac(seconds=2, rate=44100):
    """用 ffmpeg 生成一段真 FLAC（440Hz 正弦波）。"""
    fd, path = tempfile.mkstemp(suffix=".flac")
    os.close(fd)
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=%d:sample_rate=%d" % (seconds, rate),
           "-c:a", "flac", path]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
    return path


class OfflineClient(object):
    """测试不联网：联网补全一律「没查到」。"""

    available = True

    def __init__(self, *args, **kwargs):
        pass

    def resolve(self, hints):
        return None

    def cover(self, album_mid):
        return None


class WorkerLimitTest(unittest.TestCase):
    def test_backoff_and_gradual_recovery(self):
        with patch.object(job, "_memory_pressure", return_value=1) as pressure, \
             patch.object(os, "cpu_count", return_value=8), \
             patch.object(os, "getloadavg", return_value=(15, 0, 0)) as load:
            self.assertEqual(job._worker_limit(6, 6), 3)
            load.return_value = (3, 0, 0)
            self.assertEqual(job._worker_limit(3, 6), 4)
            self.assertEqual(job._worker_limit(6, 6), 6)
            pressure.return_value = 2
            self.assertEqual(job._worker_limit(6, 6), 3)
            pressure.return_value = 4
            self.assertEqual(job._worker_limit(3, 6), 1)


@unittest.skipIf(FFMPEG is None, "本机没有 ffmpeg")
class PipelineTest(unittest.TestCase):
    def setUp(self):
        self._real_client = job.meta_mod.Client
        job.meta_mod.Client = OfflineClient
        self.addCleanup(setattr, job.meta_mod, "Client", self._real_client)
        self.root = tempfile.mkdtemp(prefix="tf-flow-")
        self.in_dir = os.path.join(self.root, "in")
        os.makedirs(self.in_dir)
        self.flac = make_flac()
        with open(self.flac, "rb") as fh:
            self.palin = fh.read()
        self.key = bytes((i * 13 + 5) & 0xFF for i in range(64))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)
        try:
            os.unlink(self.flac)
        except OSError:
            pass

    def _encrypt_into(self, name, payload=None):
        payload = payload if payload is not None else self.palin
        enc = qmc2.MapCipher(self.key).decrypt(payload)
        blob = enc + selftest._make_ekey(self.key).encode("ascii") + b",123,2"
        blob = blob + struct.pack(">I", len(blob) - len(enc)) + b"QTag"
        path = os.path.join(self.in_dir, name)
        with open(path, "wb") as fh:
            fh.write(blob)
        return path

    def test_selected_files_exclude_siblings_and_old_outputs(self):
        selected = self._encrypt_into("selected.mflac")
        self._encrypt_into("unselected.mflac")
        opts = Options(input_dir=self.in_dir, input_files=[selected], online_tags=False)
        os.makedirs(opts.flac_dir)
        stale = os.path.join(opts.flac_dir, "old.flac")
        shutil.copyfile(self.flac, stale)
        events = []
        result = job.Job(opts, on_file=events.append).run()
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(result.files_found, 1)
        self.assertEqual(result.mp3_ok, 1)
        self.assertTrue(os.path.exists(stale))
        self.assertEqual(os.listdir(opts.mp3_dir), ["selected.mp3"])
        self.assertFalse(any(e.get("input", "").endswith("old.flac") for e in events))

    def test_retry_preserves_duplicate_names_and_successful_output(self):
        first = self._encrypt_into("same.mflac")
        os.makedirs(os.path.join(self.in_dir, "nested"))
        second = self._encrypt_into("nested/same.mflac")
        opts = Options(input_dir=self.in_dir, input_files=[first, second],
                       batch_files=[first, second], keep_flac=True, online_tags=False)
        self.assertTrue(job.Job(opts).run().ok)
        original = os.path.join(opts.mp3_dir, "same.mp3")
        timestamp = os.stat(original).st_mtime_ns
        os.unlink(os.path.join(opts.mp3_dir, "same (2).mp3"))
        opts.input_files = [second]
        opts.force = True
        events = []
        result = job.Job(opts, on_file=events.append).run()
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(result.files_found, 1)
        self.assertEqual(result.mp3_ok, 1)
        self.assertEqual(os.stat(original).st_mtime_ns, timestamp)
        self.assertTrue(os.path.exists(os.path.join(opts.mp3_dir, "same (2).mp3")))
        self.assertEqual([e["input"] for e in events if e["event"] == "decrypt-ok"], [second])

    def test_empty_selection_does_not_scan_directory(self):
        self._encrypt_into("not-selected.mflac")
        result = job.Job(Options(input_dir=self.in_dir, input_files=[])).run()
        self.assertEqual(result.files_found, 0)

    def test_完整流程(self):
        self._encrypt_into("曲目 A.mflac")
        opts = Options(input_dir=self.in_dir, bitrate="128k")
        logs, progress = [], []
        task = job.Job(opts, on_log=lambda lvl, msg: logs.append((lvl, msg)),
                       on_progress=progress.append)
        result = task.run()

        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(result.files_found, 1)
        self.assertEqual(result.decrypted, 1)
        self.assertEqual(result.mp3_ok, 1)

        mp3 = os.path.join(opts.mp3_dir, "曲目 A.mp3")
        self.assertTrue(os.path.exists(mp3), os.listdir(opts.mp3_dir))
        self.assertTrue(verify.verify_file(mp3)["ok"])
        # 默认不保留 FLAC
        self.assertFalse(os.path.exists(os.path.join(opts.flac_dir, "曲目 A.flac")))
        # 进度相位
        self.assertEqual({p.phase for p in progress}, {"解密", "转码"})

    def test_keep_flac(self):
        self._encrypt_into("b.mflac")
        opts = Options(input_dir=self.in_dir, keep_flac=True, bitrate="128k")
        job.run(opts)
        self.assertTrue(os.path.exists(os.path.join(opts.flac_dir, "b.flac")))
        self.assertTrue(os.path.exists(os.path.join(opts.mp3_dir, "b.mp3")))
        self.assertTrue(verify.verify_file(os.path.join(opts.flac_dir, "b.flac"))["ok"])

    def test_no_mp3_只解不转(self):
        self._encrypt_into("c.mflac")
        opts = Options(input_dir=self.in_dir, no_mp3=True)
        result = job.run(opts)
        self.assertEqual(result.decrypted, 1)
        self.assertEqual((result.mp3_ok, result.mp3_skipped), (0, 0))
        self.assertTrue(os.path.exists(os.path.join(opts.flac_dir, "c.flac")))
        self.assertFalse(os.path.exists(os.path.join(opts.mp3_dir, "c.mp3")))

    def test_二次运行全部跳过(self):
        self._encrypt_into("d.mflac")
        opts = Options(input_dir=self.in_dir, keep_flac=True, bitrate="128k")
        job.run(opts)
        again = job.run(opts)
        self.assertEqual(again.decrypt_skipped, 1)
        self.assertEqual(again.decrypted, 0)
        self.assertEqual(again.mp3_skipped, 1)

    def test_force_重新生成(self):
        self._encrypt_into("e.mflac")
        opts = Options(input_dir=self.in_dir, keep_flac=True, bitrate="128k")
        job.run(opts)
        again = job.run(Options(input_dir=self.in_dir, keep_flac=True, bitrate="128k", force=True))
        self.assertEqual(again.decrypt_skipped, 0)
        self.assertEqual(again.decrypted, 1)
        self.assertEqual(again.mp3_ok, 1)

    def test_坏文件不影响好文件(self):
        self._encrypt_into("good.mflac")
        with open(os.path.join(self.in_dir, "broken.mflac"), "wb") as fh:
            fh.write(b"\x00" * 300)   # 尾部认不出来
        result = job.run(Options(input_dir=self.in_dir, bitrate="128k"))
        self.assertEqual(result.decrypted, 1)
        self.assertEqual(result.decrypt_failed, 1)
        self.assertTrue(any(e.stage == "decrypt" for e in result.errors))

    def test_取消(self):
        self._encrypt_into("f.mflac")
        opts = Options(input_dir=self.in_dir, bitrate="128k")
        task = job.Job(opts)
        task.cancel()
        result = task.run()
        self.assertTrue(result.cancelled)
        self.assertFalse(result.ok)

    def test_并发转码(self):
        for i in range(4):
            self._encrypt_into("p%d.mflac" % i)
        opts = Options(input_dir=self.in_dir, bitrate="128k", jobs=4, keep_flac=True)
        result = job.run(opts)
        self.assertEqual(result.decrypted, 4)
        self.assertEqual(result.mp3_ok, 4)
        for i in range(4):
            self.assertTrue(verify.verify_file(os.path.join(opts.mp3_dir, "p%d.mp3" % i))["ok"])

    def test_mp3_only_never_removes_retained_flac(self):
        self._encrypt_into("keep.mflac")
        opts = Options(input_dir=self.in_dir, keep_flac=True)
        job.run(opts)
        flac = Path(opts.flac_dir, "keep.flac")
        before = flac.read_bytes(), flac.stat().st_mtime_ns
        opts.keep_flac = False
        self.assertEqual(job.run(opts).mp3_skipped, 1)
        Path(opts.mp3_dir, "keep.mp3").unlink()
        self.assertEqual(job.run(opts).mp3_ok, 1)
        opts.force = True
        self.assertEqual(job.run(opts).mp3_ok, 1)
        self.assertEqual((flac.read_bytes(), flac.stat().st_mtime_ns), before)

    def test_incremental_skips_decrypt_and_detects_changes(self):
        src = self._encrypt_into("repeat.mflac")
        opts = Options(input_dir=self.in_dir)
        self.assertEqual(job.run(opts).mp3_ok, 1)
        with patch.object(job.decrypt, "decrypt_file", side_effect=AssertionError("unexpected decrypt")) as decrypt:
            result = job.run(opts)
            self.assertEqual((result.decrypt_skipped, result.mp3_skipped), (1, 1))
            decrypt.assert_not_called()
        opts.bitrate = "320k"
        self.assertEqual(job.run(opts).mp3_ok, 1)
        stamp = os.stat(src).st_mtime_ns + 1000000000
        os.utime(src, ns=(stamp, stamp))
        self.assertEqual(job.run(opts).mp3_ok, 1)

    def test_invalid_legacy_outputs_rebuilt_without_index(self):
        self._encrypt_into("broken.mflac")
        opts = Options(input_dir=self.in_dir, keep_flac=True, verify_output=True)
        for folder, ext in ((opts.flac_dir, "flac"), (opts.mp3_dir, "mp3")):
            os.makedirs(folder)
            Path(folder, "broken." + ext).write_bytes(b"")
        result = job.run(opts)
        self.assertEqual((result.decrypted, result.mp3_ok), (1, 1))
        self.assertTrue(verify.verify_file(os.path.join(opts.mp3_dir, "broken.mp3"))["ok"])

    def test_force_failure_preserves_previous_mp3(self):
        self._encrypt_into("safe.mflac")
        opts = Options(input_dir=self.in_dir)
        job.run(opts)
        mp3 = Path(opts.mp3_dir, "safe.mp3")
        old = mp3.read_bytes()
        opts.force = True
        def interrupted(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"partial")
            return False, "interrupted"
        with patch.object(audio, "transcode_to_mp3", side_effect=interrupted):
            result = job.run(opts)
        self.assertFalse(result.ok)
        self.assertEqual(result.mp3_failed, 1)
        self.assertEqual(mp3.read_bytes(), old)
        self.assertEqual(list(mp3.parent.iterdir()), [mp3])

    def test_different_containers_share_stem_namespace(self):
        self._encrypt_into("same.mflac")
        ogg = Path(self.root, "other.ogg")
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=880:duration=1", "-c:a", "vorbis", "-strict", "-2",
                        "-ac", "2", str(ogg)], check=True)
        self._encrypt_into("same.mgg", ogg.read_bytes())
        opts = Options(input_dir=self.in_dir, jobs=2, verify_output=True)
        result = job.run(opts)
        self.assertEqual(result.mp3_ok, 2, result.to_dict())
        files = sorted(Path(opts.mp3_dir).glob("*.mp3"))
        self.assertEqual([p.name for p in files], ["same (2).mp3", "same.mp3"])
        lengths = []
        for path in files:
            raw = subprocess.check_output([FFMPEG, "-v", "error", "-i", str(path),
                                           "-ac", "1", "-ar", "8000", "-f", "s16le", "-"])
            lengths.append(round(len(raw) / 16000))
        self.assertEqual(sorted(lengths), [1, 2])
        self.assertEqual(job.run(opts).mp3_skipped, 2)

    def test_separate_batches_do_not_reuse_unrelated_mp3(self):
        a = self._encrypt_into("same.mflac")
        os.mkdir(os.path.join(self.in_dir, "dir"))
        b = self._encrypt_into("dir/same.mflac")
        for path in (a, b):
            opts = Options(input_dir=self.in_dir, input_files=[path])
            self.assertEqual(job.run(opts).mp3_ok, 1)
        self.assertEqual(len(list(Path(opts.mp3_dir).glob("*.mp3"))), 2)

    def test_pipeline_overlaps_and_limits_pending_files(self):
        for i in range(5):
            self._encrypt_into("%d.mflac" % i)
        opts = Options(input_dir=self.in_dir, jobs=1)
        second = threading.Event()
        first = threading.Event()
        observed = []
        def observe(ev):
            if ev["event"] == "transcode-start" and not first.is_set():
                first.set()
                observed.append(second.wait(3))
            if ev["event"] == "decrypt-ok" and ev["input"].endswith("1.mflac"):
                observed.append(first.wait(3))
                second.set()
            if ev["event"] == "decrypt-ok":
                observed.append(len(list(Path(opts.flac_dir).rglob("*.flac"))) <= 2)
        result = job.run(opts, on_file=observe)
        self.assertEqual(result.mp3_ok, 5)
        self.assertTrue(all(observed), observed)

    def test_cancel_during_transcode_cleans_staging_files(self):
        for i in range(4):
            self._encrypt_into("%d.mflac" % i)
        opts = Options(input_dir=self.in_dir, jobs=1)
        def cancel(ev):
            if ev["event"] == "transcode-start":
                task.cancel()
        task = job.Job(opts, on_file=cancel)
        result = task.run()
        self.assertTrue(result.cancelled)
        self.assertEqual(result.mp3_ok, 1)
        self.assertEqual(os.listdir(opts.flac_dir), [])
        self.assertEqual(os.listdir(opts.mp3_dir), ["0.mp3"])

    def test_direct_mp3_does_not_collide_with_staging(self):
        from tunefree_backend import qmc1
        payload = subprocess.check_output([FFMPEG, "-v", "error", "-i", self.flac, "-f", "mp3", "-"])
        Path(self.in_dir, "direct.qmc3").write_bytes(qmc1.Qmc1Cipher().decrypt(payload))
        self._encrypt_into("1.mflac")
        opts = Options(input_dir=self.in_dir, jobs=2, verify_output=True)
        result = job.run(opts)
        self.assertEqual(result.mp3_ok, 2, result.to_dict())
        self.assertEqual(Path(opts.mp3_dir, "direct.mp3").read_bytes(), payload)
        self.assertTrue(verify.verify_file(os.path.join(opts.mp3_dir, "1.mp3"))["ok"])

    def test_corrupt_index_falls_back_to_file_checks(self):
        self._encrypt_into("song.mflac")
        opts = Options(input_dir=self.in_dir)
        self.assertEqual(job.run(opts).mp3_ok, 1)
        Path(opts.output_root, ".tunefree.sqlite3").write_bytes(b"corrupt" * 100)
        logs = []
        result = job.run(opts, on_log=lambda level, msg: logs.append(msg))
        self.assertTrue(any("索引" in text for text in logs))
        self.assertEqual(result.mp3_skipped, 1)

    def test_bitrate_change_reuses_retained_audio(self):
        self._encrypt_into("quality.mflac")
        opts = Options(input_dir=self.in_dir, keep_flac=True, bitrate="128k")
        self.assertEqual(job.run(opts).mp3_ok, 1)
        flac = Path(opts.flac_dir, "quality.flac")
        mp3 = Path(opts.mp3_dir, "quality.mp3")
        stamp, size = flac.stat().st_mtime_ns, mp3.stat().st_size
        opts.bitrate = "320k"
        result = job.run(opts)
        self.assertEqual((result.decrypt_skipped, result.mp3_ok), (1, 1))
        self.assertEqual(flac.stat().st_mtime_ns, stamp)
        self.assertGreater(mp3.stat().st_size, size)

    def test_空目录(self):
        result = job.run(Options(input_dir=self.in_dir))
        self.assertEqual(result.files_found, 0)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
