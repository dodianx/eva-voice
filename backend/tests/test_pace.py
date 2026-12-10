import os

# app.config 在 import 时就按当时的环境变量冻结 Settings（模块级单例），
# 必须抢在任何 app 模块被 import 前备好测试环境（与 test_relay 保持一致），
# 否则全套连跑时 relay 测试会拿到空 Key / 默认地址而被 mock 拒掉。
os.environ["GLM_WS_URL"] = "ws://127.0.0.1:18765"
os.environ["GLM_API_KEY"] = "test"

import math
from array import array
from types import SimpleNamespace

from app.cascade_session import CascadeSession, _spoken_chars, _stretch_pcm


def _pcm(seconds: float, rate: int = 24000) -> bytes:
    a = array("h", (int(8000 * math.sin(2 * math.pi * 220 * i / rate))
                    for i in range(int(seconds * rate))))
    return a.tobytes()


def _session():
    s = CascadeSession.__new__(CascadeSession)
    s.cfg = SimpleNamespace(pace_normalize=True, output_sample_rate=24000)
    s._pace_ref = None
    return s


def test_stretch_scales_duration():
    pcm = _pcm(1.0)
    assert abs(len(_stretch_pcm(pcm, 1.1)) / len(pcm) - 1.1) < 0.05
    assert abs(len(_stretch_pcm(pcm, 0.9)) / len(pcm) - 0.9) < 0.05


def test_stretch_keeps_pitch():
    # 220Hz 正弦拉长 14%：过零率估出的音高应基本不变（重采样版会掉到约 193Hz）
    out = _stretch_pcm(_pcm(1.0), 1.14)
    a = array("h")
    a.frombytes(out)
    mid = a[len(a) // 4: len(a) * 3 // 4]
    crossings = sum(1 for i in range(1, len(mid))
                    if (mid[i - 1] < 0) != (mid[i] < 0))
    freq = crossings / 2 / (len(mid) / 24000)
    assert abs(freq - 220) / 220 < 0.06


def test_spoken_chars_skips_punctuation():
    assert _spoken_chars("你好呀，今天怎么样？") == 8


def test_normalize_pulls_fast_segment_back():
    s = _session()
    text = "这是一个用来测试语速归一化的句子"  # 16 个能出声的字
    slow = _pcm(1.6)   # 10 字/秒
    assert s._normalize_pace(text, slow) == slow  # 第一段只立参考、不动
    fast = _pcm(1.1)   # 约 14.5 字/秒，明显偏快
    out = s._normalize_pace(text, fast)
    assert len(out) > len(fast)                    # 被拉长 = 放慢
    assert len(out) <= len(fast) * 1.14 + 4        # 修正封顶 14%


def test_normalize_leaves_similar_pace_alone():
    s = _session()
    text = "这是一个用来测试语速归一化的句子"
    s._normalize_pace(text, _pcm(1.6))
    same = _pcm(1.58)  # 语速几乎一样
    assert s._normalize_pace(text, same) == same
