"""ゲーム内のドット数字をテンプレート照合で読む（templates/digits/<d>_*.png）"""
import os, glob, cv2, numpy as np

TDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "digits")
SZ = (14, 22)


def glyphs(cell, thr=110):
    """セル画像→各文字の2値画像リスト（左から）"""
    g = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
    m = (g < thr).astype(np.uint8)
    cols = m.sum(0) > 0
    for i in range(1, len(cols) - 2):  # 1〜2pxの切れ目はつなげる
        if not cols[i] and cols[i - 1] and cols[i + 1]: cols[i] = True
    out, x = [], 0
    while x < len(cols):
        if cols[x]:
            x0 = x
            while x < len(cols) and cols[x]: x += 1
            sub = m[:, x0:x]; ys = np.where(sub.sum(1) > 0)[0]
            if len(ys) and (x - x0) >= 3 and (ys[-1] - ys[0]) >= 10:
                out.append(cv2.resize(sub[ys[0]:ys[-1] + 1] * 255, SZ, interpolation=cv2.INTER_AREA))
        x += 1
    return out


def load():
    t = {}
    for p in glob.glob(os.path.join(TDIR, "*.png")):
        t.setdefault(os.path.basename(p)[0], []).append(cv2.imread(p, 0).astype(np.float32))
    return t


_T = None


def read(cell):
    global _T
    if _T is None: _T = load()
    s = ""
    for gimg in glyphs(cell):
        best, bd = "?", 1e9
        for d, lst in _T.items():
            for tm in lst:
                v = np.abs(tm - gimg.astype(np.float32)).mean()
                if v < bd: bd, best = v, d
        s += best if bd < 40 else "?"
    return s


def save(cell, labels, tag):
    gs = glyphs(cell)
    assert len(gs) == len(labels), (len(gs), labels)
    os.makedirs(TDIR, exist_ok=True)
    for g, l in zip(gs, labels):
        cv2.imwrite(os.path.join(TDIR, f"{l}_{tag}.png"), g)
