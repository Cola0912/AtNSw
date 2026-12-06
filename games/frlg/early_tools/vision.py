"""画面判定（960x540に縮小したフレームで判定する）"""
import cv2
import numpy as np

W, H = 960, 540


def small(frame):
    return cv2.resize(frame, (W, H)) if frame.shape[1] != W else frame


def is_dialog(frame) -> bool:
    """画面下部の会話ウィンドウ（白地＋水色枠）があるか"""
    f = small(frame)
    box = f[392:500, 140:820].astype(int)
    white = (box.min(axis=2) > 225).mean()
    border = f[440:450, 112:122].reshape(-1, 3).mean(0)
    return white > 0.55 and np.abs(border - (230, 223, 206)).max() < 30


def is_black(frame) -> bool:
    """暗転中（画面遷移）"""
    return small(frame)[0:520, 90:870].mean() < 8


def is_battle_box(frame) -> bool:
    """戦闘中の下部メッセージ枠（紺地）があるか"""
    f = small(frame)
    m = f[400:480, 130:500].reshape(-1, 3).mean(0)
    return 80 < m[0] < 150 and 60 < m[1] < 120 and 30 < m[2] < 100 and m[0] > m[2] + 25
