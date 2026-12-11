"""mGBA の窓を Windows API で直接つつく（PowerShell を挟まない）。

- 出てくるモーダルの小窓（「未実装の BIOS 呼び出し」など）を閉じる。閉じないとエミュレーションごと止まる。
- F12（画面の保存）などのキーを窓へ送る。PostMessage なので前面にしなくてよい。
"""
import ctypes
import ctypes.wintypes as wt

u32 = ctypes.WinDLL('user32', use_last_error=True)
WM_KEYDOWN, WM_KEYUP, WM_CLOSE, BM_CLICK = 0x0100, 0x0101, 0x0010, 0x00F5
ENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def windows_of(pid):
    out = []

    def cb(hwnd, _):
        p = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            buf = ctypes.create_unicode_buffer(256)
            u32.GetClassNameW(hwnd, buf, 256)
            t = ctypes.create_unicode_buffer(256)
            u32.GetWindowTextW(hwnd, t, 256)
            out.append((hwnd, buf.value, t.value, bool(u32.IsWindowVisible(hwnd))))
        return True

    u32.EnumWindows(ENUMPROC(cb), 0)
    return out


def main_window(pid):
    for hwnd, cls, title, vis in windows_of(pid):
        if vis and 'mGBA' in title:
            return hwnd
    return None


def close_dialogs(pid):
    """mGBA が出したモーダルの小窓を閉じる。閉じた数を返す"""
    n = 0
    for hwnd, cls, title, vis in windows_of(pid):
        if vis and cls == '#32770':        # Windows の標準ダイアログ
            u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            n += 1
    return n


def focus(hwnd):
    """窓を前面にする。Qt のショートカット（F12 など）は前面のときしか効かないため"""
    u32.ShowWindow(hwnd, 9)              # SW_RESTORE
    u32.SetForegroundWindow(hwnd)
    return u32.GetForegroundWindow() == hwnd


def tap(hwnd, vk, hold_ms=120):
    sc = u32.MapVirtualKeyW(vk, 0)
    down = 1 | (sc << 16)
    up = down | 0xC0000000
    u32.PostMessageW(hwnd, WM_KEYDOWN, vk, down)
    import time
    time.sleep(hold_ms / 1000)
    u32.PostMessageW(hwnd, WM_KEYUP, vk, up)
