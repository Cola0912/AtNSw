"""pokefirered の #define 定数（数値）を読む。式は四則・シフト・ビット演算だけ評価し、解決できないものは載せない"""
import ast
import operator
import re

from common.paths import PFR

DEFINE_RE = re.compile(r"^\s*#define\s+([A-Za-z_]\w*)\s+(.+?)\s*(?://.*|/\*.*)?$")
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv,
       ast.Div: operator.floordiv, ast.LShift: operator.lshift, ast.RShift: operator.rshift,
       ast.BitOr: operator.or_, ast.BitAnd: operator.and_, ast.BitXor: operator.xor, ast.Mod: operator.mod}


def _eval(node, env):
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.Name):
        v = env.get(node.id)
        if isinstance(v, int):
            return v
        raise KeyError(node.id)
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_eval(node.left, env), _eval(node.right, env))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.Invert)):
        v = _eval(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else ~v
    raise ValueError


def load_constants():
    raw = {}
    files = sorted((PFR / "include/constants").glob("*.h")) + [PFR / "include/gba/defines.h"]
    for f in files:
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = DEFINE_RE.match(line)
            if m and "(" not in m.group(1):
                raw.setdefault(m.group(1), m.group(2))
    env = {}
    for _ in range(8):
        changed = False
        for k, expr in raw.items():
            if k in env:
                continue
            e = expr.replace("/", "//").replace("////", "//")
            e = re.sub(r"\b(0x[0-9A-Fa-f]+|\d+)[uUlL]+\b", r"\1", e)
            try:
                env[k] = _eval(ast.parse(e, mode="eval").body, env)
                changed = True
            except Exception:
                pass
        if not changed:
            break
    return env
