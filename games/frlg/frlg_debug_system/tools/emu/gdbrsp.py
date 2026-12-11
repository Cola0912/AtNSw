"""mGBA の GDB スタブと直接話す小さな客（GDB を間に挟まない）。

mGBA を `-g` で起動すると 127.0.0.1:2345 で待つ。GDB を通すと 1 フレームごとの停止で
18 fps まで落ちるが、こちらは必要なときだけ止めるので速い。
レジスタの並びは GDB の ARM 既定（0〜15 = r0〜r15、16〜23 = f0〜f7、24 = fps、25 = cpsr）。
"""
import socket
import time


class RspError(Exception):
    pass


class Rsp:
    def __init__(self, host='127.0.0.1', port=2345, timeout=10.0):
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)   # これが無いと 1 往復 40 ms 待たされる
        self.s.settimeout(timeout)
        self.buf = b''
        self.running = False

    # --- 下まわり ---
    def _send(self, body):
        c = sum(body.encode()) & 0xFF
        self.s.sendall(f'${body}#{c:02x}'.encode())

    def _recv_raw(self):
        while True:
            i = self.buf.find(b'#')
            if i >= 0 and len(self.buf) >= i + 3:
                j = self.buf.find(b'$')
                if j < 0 or j > i:
                    self.buf = self.buf[i + 3:]; continue
                body = self.buf[j + 1:i].decode('latin1')
                self.buf = self.buf[i + 3:]
                self.s.sendall(b'+')
                return body
            d = self.s.recv(4096)
            if not d:
                raise RspError('mGBA との繋がりが切れた')
            self.buf += d

    def cmd(self, body):
        """返事が来る命令（止まっているときに使う）"""
        self._send(body)
        r = self._recv_raw()
        if r.startswith('E'):
            raise RspError(f'{body!r} に {r}')
        return r

    # --- 止める・走らせる ---
    def cont(self):
        self._send('c'); self.running = True

    def interrupt(self):
        if not self.running:
            return None
        self.s.sendall(b'\x03')
        r = self._recv_raw(); self.running = False
        return r

    def wait_stop(self, timeout=60.0):
        """走らせたまま、ブレークポイントで止まるのを待つ"""
        end = time.time() + timeout
        old = self.s.gettimeout()
        try:
            while time.time() < end:
                self.s.settimeout(max(0.1, end - time.time()))
                try:
                    r = self._recv_raw(); self.running = False; return r
                except socket.timeout:
                    continue
        finally:
            self.s.settimeout(old)
        raise RspError('止まらなかった')

    def step(self):
        self._send('s'); return self._recv_raw()

    # --- メモリ ---
    def read(self, addr, n):
        out = b''
        while n > 0:
            k = min(n, 512)
            out += bytes.fromhex(self.cmd(f'm{addr:x},{k:x}'))
            addr += k; n -= k
        return out

    def write(self, addr, data):
        for i in range(0, len(data), 512):
            c = data[i:i + 512]
            self.cmd(f'M{addr + i:x},{len(c):x}:{c.hex()}')

    def u32(self, addr):
        return int.from_bytes(self.read(addr, 4), 'little')

    def u16(self, addr):
        return int.from_bytes(self.read(addr, 2), 'little')

    # --- レジスタ ---
    def regs(self):
        h = self.cmd('g')
        w = [int.from_bytes(bytes.fromhex(h[i * 8:i * 8 + 8]), 'little') for i in range(16)]
        cpsr = int.from_bytes(bytes.fromhex(h[25 * 8:25 * 8 + 8]), 'little') if len(h) >= 26 * 8 else None
        return w, cpsr

    def set_reg(self, n, v):
        self.cmd(f'P{n:x}={v.to_bytes(4, "little").hex()}')

    # --- ブレークポイント ---
    def bp(self, addr, kind=2):
        self.cmd(f'Z0,{addr:x},{kind}')

    def bp_del(self, addr, kind=2):
        self.cmd(f'z0,{addr:x},{kind}')

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass
