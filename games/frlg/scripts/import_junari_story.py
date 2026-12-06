"""ジュナリ氏の FRLG_Auto_Story.py（Poke-Controller 用）から、ストーリー各段階の操作列を抽出する。
- 相手のコードは複製しない。ローカルの原本を読み、操作の種類・引数・行番号・ラベル文字列だけをJSONにする
- 出力は data/story_replay/actions.json（data/ は公開対象外。原本のライセンスは個人使用のみ・頒布禁止）
- 条件分岐は CONFIG で評価できるもの（self.gosanke == ... 等）だけ選ぶ。画面判定など評価できない分岐は "branch" として残す
使い方: python scripts/import_junari_story.py F:/AutoNSW/external/ref/junari_frlg/extracted/FRLG_Auto_Story.py"""
import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from common.paths import DATA  # noqa: E402

CONFIG = {   # ユーザー方針: 主人公男・ヒトカゲ・Switch・日本語・ファイアレッド
    "gosanke": "ヒトカゲ", "console": "Switch", "language": "日本語", "gender": "男主人公",
    "version": "ファイアレッド", "lan": "JP",
}
HAT = {"TOP": "UP", "BTM": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT"}
UNKNOWN = object()


def const(node):
    try:
        return ast.literal_eval(node)
    except Exception:
        return UNKNOWN


def hat(node):
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "Hat":
        return HAT.get(node.attr, node.attr)
    return None


def button(node):
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "Button":
        return node.attr
    return None


def raw_dir(cmd):
    """Poke-Controller のシリアル文字列から方向を読む。
    'btn hat lx ly rx ry'（16進）。hat: 0上 2右 4下 6左 8中立。左スティック: lx ff右 00左 / ly ff下 00上"""
    p = cmd.split()
    if len(p) < 6:
        return None
    hat_v = int(p[1], 16)
    hats = {0: "UP", 2: "RIGHT", 4: "DOWN", 6: "LEFT"}
    if hat_v in hats:
        return hats[hat_v]
    lx, ly = int(p[2], 16), int(p[3], 16)
    if lx >= 0xC0:
        return "RIGHT"
    if lx <= 0x40:
        return "LEFT"
    if ly >= 0xC0:
        return "DOWN"
    if ly <= 0x40:
        return "UP"
    return None


def eval_test(t):
    """True / False / UNKNOWN"""
    if isinstance(t, ast.BoolOp):
        vals = [eval_test(v) for v in t.values]
        if isinstance(t.op, ast.And):
            if False in vals:
                return False
            return True if all(v is True for v in vals) else UNKNOWN
        if True in vals:
            return True
        return False if all(v is False for v in vals) else UNKNOWN
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        v = eval_test(t.operand)
        return UNKNOWN if v is UNKNOWN else (not v)
    if isinstance(t, ast.Compare) and len(t.ops) == 1:
        left = t.left
        if isinstance(left, ast.Attribute) and isinstance(left.value, ast.Name) and left.value.id == "self" \
                and left.attr in CONFIG:
            right = const(t.comparators[0])
            if right is UNKNOWN:
                return UNKNOWN
            lv = CONFIG[left.attr]
            op = t.ops[0]
            if isinstance(op, ast.Eq):
                return lv == right
            if isinstance(op, ast.NotEq):
                return lv != right
            if isinstance(op, ast.In):
                return lv in right
            if isinstance(op, ast.NotIn):
                return lv not in right
    return UNKNOWN


def call_op(c: ast.Call):
    if not (isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name) and c.func.value.id == "self"):
        return None
    name, a = c.func.attr, c.args
    kw = {k.arg: const(k.value) for k in c.keywords}
    kw = {k: (None if v is UNKNOWN else v) for k, v in kw.items()}
    line = c.lineno
    if name == "move_Field":
        n = const(a[1]) if len(a) > 1 else UNKNOWN
        return {"op": "move", "dir": hat(a[0]), "n": None if n is UNKNOWN else n,
                "mode": kw.get("mode", "A"), "cd": kw.get("cd", 0), "line": line}
    if name == "pokemon_battle_MOVE":
        n = const(a[1]) if len(a) > 1 else UNKNOWN
        mode2 = kw.get("mode2", const(a[3]) if len(a) > 3 else "A")
        return {"op": "move_battle", "dir": hat(a[0]), "n": None if n is UNKNOWN else n, "mode": mode2, "line": line}
    if name == "press":
        h, b = hat(a[0]) if a else None, button(a[0]) if a else None
        return {"op": "tap", "dir": h, "line": line} if h else {"op": "button", "name": b, "line": line}
    if name == "pressRep":
        n = const(a[1]) if len(a) > 1 else UNKNOWN
        h, b = hat(a[0]) if a else None, button(a[0]) if a else None
        return {"op": "tap_rep" if h else "button_rep", "dir": h, "name": b, "n": None if n is UNKNOWN else n, "line": line}
    if name == "jprint":
        s = a[0]
        txt = s.value if isinstance(s, ast.Constant) else ast.unparse(s)
        return {"op": "label", "text": txt, "line": line}
    if name == "message_skip":
        return {"op": "msg", "line": line}
    if name in ("pokemon_battle", "pokemon_cathc"):
        return {"op": "battle", "line": line}
    if name == "sendCommand" and a and isinstance(a[0], ast.Constant) and isinstance(a[0].value, str):
        d = raw_dir(a[0].value)
        if d:
            return {"op": "raw_dir", "dir": d, "sec": kw.get("wait"), "line": line}
        return {"op": "raw_neutral", "line": line}
    if name == "use_Fly":
        return {"op": "fly", "args": [ast.unparse(x) for x in a] + [f"{k}={v}" for k, v in kw.items()], "line": line}
    return {"op": "call", "name": name, "line": line}


def linearize(stmts):
    out = []
    for s in stmts:
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
            op = call_op(s.value)
            if op:
                out.append(op)
        elif isinstance(s, ast.If):
            # if not self.X(...): return False → X を実行したとみなす（失敗時はリセット）
            t = s.test
            if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not) and isinstance(t.operand, ast.Call) and \
                    len(s.body) == 1 and isinstance(s.body[0], ast.Return):
                op = call_op(t.operand)
                if op:
                    out.append(op)
                continue
            v = eval_test(t)
            if v is True:
                out += linearize(s.body)
            elif v is False:
                out += linearize(s.orelse)
            else:
                out.append({"op": "branch", "test": ast.unparse(t)[:120], "line": s.lineno,
                            "body": linearize(s.body), "orelse": linearize(s.orelse)})
        elif isinstance(s, ast.For):
            it = s.iter
            if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range" and len(it.args) == 1 \
                    and const(it.args[0]) is not UNKNOWN:
                body = linearize(s.body)
                for _ in range(const(it.args[0])):
                    out += body
            else:
                out.append({"op": "loop", "kind": "for", "line": s.lineno, "body": linearize(s.body)})
        elif isinstance(s, ast.While):
            out.append({"op": "loop", "kind": "while", "test": ast.unparse(s.test)[:120], "line": s.lineno,
                        "body": linearize(s.body)})
        elif isinstance(s, ast.Return):
            out.append({"op": "return", "line": s.lineno})
            break
    return out


def main(path):
    src = Path(path).read_text(encoding="utf-8")
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    stories = {}
    for f in cls.body:
        if isinstance(f, ast.FunctionDef) and (f.name.startswith("story")):
            stories[f.name] = {"line": f.lineno, "actions": linearize(f.body)}
    # 段階名（do() 内の cb_restart_flag リスト）
    names = []
    for n in ast.walk(cls):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == "cb_restart_flag" for t in n.targets):
            names = [const(e) for e in n.value.elts]
    out = {"source": str(path), "config": CONFIG, "stage_names": names, "stories": stories,
           "note": "原本: ジュナリ氏 FRLG_Auto_Story.py ver1.2.0（個人使用のみ・頒布禁止）。本JSONも頒布しないこと"}
    d = DATA / "story_replay"
    d.mkdir(parents=True, exist_ok=True)
    (d / "actions.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    cnt = {k: len(v["actions"]) for k, v in stories.items()}
    print("段階数", len(stories), "操作数(上位階層)", sum(cnt.values()))
    return out


if __name__ == "__main__":
    main(sys.argv[1])
