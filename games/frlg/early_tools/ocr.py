"""Windows標準OCRの呼び出し（PowerShell 5経由）。画像の一部を切り出し拡大してから読む。"""
import os, subprocess, tempfile, cv2

_PS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ocr.ps1")


def ocr(img, box=None, scale=2, lang="ja") -> list[str]:
    """img: BGR画像（960x540想定）。box=(x0,y0,x1,y1)。戻り値: 行のリスト（日本語は文字間の空白を除去）"""
    if box:
        x0, y0, x1, y1 = box; img = img[y0:y1, x0:x1]
    if scale != 1:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    fd, p = tempfile.mkstemp(suffix=".png"); os.close(fd)
    try:
        cv2.imwrite(p, img)
        out = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _PS, p, lang],
                             capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    finally:
        os.remove(p)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return [l.replace(" ", "") for l in lines] if lang == "ja" else lines
