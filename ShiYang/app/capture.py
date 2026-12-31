import mss
import numpy as np


class ScreenCapture:
    """复用 mss 会话，避免轮询时反复创建 GDI 句柄"""

    def __init__(self):
        self._sct = mss.mss()

    def grab(self, region):
        """region=(left, top, width, height)，返回 OpenCV 使用的 BGR 数组"""
        left, top, width, height = (int(v) for v in region)
        if width <= 0 or height <= 0:
            raise ValueError("截图区域的宽高必须大于 0")
        monitor = {"left": left, "top": top, "width": width, "height": height}
        raw = self._sct.grab(monitor)
        # mss 返回 BGRA：直接从缓冲区取视图再裁掉 Alpha，只做一次连续内存拷贝（4K 下每帧省约 25MB 复制）
        bgra = raw.bgra if hasattr(raw, "bgra") else bytes(np.asarray(raw))
        frame = np.frombuffer(bgra, dtype=np.uint8).reshape(int(raw.height), int(raw.width), 4)
        return np.ascontiguousarray(frame[:, :, :3])

    def close(self):
        self._sct.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
