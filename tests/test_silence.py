"""합성 오디오: 2초 말 / 1.5초 무음 / 2초 말 / 0.3초 쉼 / 1초 말."""
import shutil
import wave

import numpy as np
import pytest

from core.silence import SilenceParams, apply_padding, detect_ffmpeg, detect_from_curve, parse_silencedetect
from core.waveform import SAMPLE_RATE, db_curve, decode_pcm

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")


@pytest.fixture(scope="module")
def synth_wav(tmp_path_factory):
    sr = SAMPLE_RATE
    rng = np.random.default_rng(0)

    def speech(sec):
        t = np.arange(int(sr * sec)) / sr
        return 0.3 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t) ** 2)

    def quiet(sec):
        return 0.0005 * rng.standard_normal(int(sr * sec))   # 약 -66dBFS 바닥 소음

    x = np.concatenate([speech(2), quiet(1.5), speech(2), quiet(0.3), speech(1)])
    path = tmp_path_factory.mktemp("한글 경로") / "합성 오디오.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def test_curve_detects_single_silence(synth_wav):
    curve = db_curve(decode_pcm(synth_wav))
    assert len(curve) == 680
    for rel, thr in [(True, -25), (False, -40)]:
        p = SilenceParams(threshold_db=thr, relative=rel, min_silence=0.5, padding=0.0)
        assert detect_from_curve(curve, p) == [(2.0, 3.5)]


def test_padding(synth_wav):
    curve = db_curve(decode_pcm(synth_wav))
    p = SilenceParams(threshold_db=-25, min_silence=0.5, padding=0.15)
    assert detect_from_curve(curve, p) == [(2.15, 3.35)]
    assert apply_padding([(1.0, 1.2)], 0.15) == []


def test_ffmpeg_silencedetect_agrees(synth_wav):
    res = detect_ffmpeg(synth_wav, -40, 0.5, duration=7.3)
    assert len(res) == 1
    s, e = res[0]
    assert abs(s - 2.0) < 0.02 and abs(e - 3.5) < 0.02


def test_parse_open_ended():
    err = "[silencedetect @ x] silence_start: 5.5\n"
    assert parse_silencedetect(err, duration=8.0) == [(5.5, 8.0)]
