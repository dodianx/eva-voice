import os

# 与 test_relay 一致：抢在 app 模块 import 前备好测试环境
# （app.config 在 import 时按当时环境冻结 Settings 单例）。
os.environ["GLM_WS_URL"] = "ws://127.0.0.1:18765"
os.environ["GLM_API_KEY"] = "test"

from app.cascade_session import _now


def test_now_is_shanghai_time():
    # Eva 的时间感必须按 Asia/Shanghai（UTC+8），不能跟容器时区走
    assert _now().utcoffset().total_seconds() == 8 * 3600
