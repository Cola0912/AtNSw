"""キャプチャボード映像の取得（OpenCV / DirectShow）"""
from __future__ import annotations

import os
import threading
import time

import cv2
import numpy as np


def list_cameras(max_index: int = 8) -> list[tuple[int, tuple[int, int]]]:
    found = []
    for i in range(max_index):
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
        if cap.isOpened():
            ok, frame = cap.read()
            if ok and frame is not None:
                found.append((i, (frame.shape[1], frame.shape[0])))
        cap.release()
    return found


# 既定のカメラ番号。4=キャプチャボード直接、3=OBS仮想カメラ（OBSで映像を見ながら使う場合）
DEFAULT_INDEX = int(os.environ.get("AUTONSW_CAM", "3"))


class Capture:
    """別スレッドで最新フレームを保持する"""

    def __init__(self, index: int | None = None, width: int = 1920, height: int = 1080, fps: int = 30):
        if index is None:
            index = DEFAULT_INDEX
        self.cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not self.cap.isOpened():
            raise RuntimeError(f"camera {index} を開けません（他のアプリが使用中の可能性）")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_FPS, fps)
        self._frame: np.ndarray | None = None
        self._t = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._loop, daemon=True)
        self._th.start()

    def _loop(self):
        while not self._stop.is_set():
            ok, f = self.cap.read()
            if ok and f is not None:
                with self._lock:
                    self._frame = f
                    self._t = time.monotonic()
            else:
                time.sleep(0.01)

    def frame(self, max_age: float = 1.0, timeout: float = 3.0) -> np.ndarray:
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                if self._frame is not None and time.monotonic() - self._t <= max_age:
                    return self._frame.copy()
            if time.monotonic() > deadline:
                raise RuntimeError("フレームを取得できません")
            time.sleep(0.01)

    def close(self):
        self._stop.set()
        self._th.join(timeout=1)
        self.cap.release()
