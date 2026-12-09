"""ダブルバトル（2 対 2 のトレーナー戦）の行動選び。runner.handle_ui の battle_menu から呼ぶ。

pokefirered（非公式の逆アセンブル）で確かめた操作:
- 1 ターンに「〜は どうする?」が 2 回出る（左 → 右。倒れて控えがいない側は出ない）。自分の左は戦闘中の手持ち画面の 1 番目、右は 2 番目
  （battle_controller_player.c / party_menu.c の gBattlePartyCurrentOrder）
- 技を選んだあと、対象を 1 匹選ぶ技（MOVE_TARGET_SELECTED）は対象を選ぶ画面になる。初めは相手の左（いなければ相手の右）。
  左・上キーで [自分の左, 自分の右, 相手の右, 相手の左] を逆に、右・下キーで順に回る。自分自身と、いない場所は飛ばす
  （HandleInputChooseTarget）。だから 相手の左から 左 1 回 = 相手の右、右 1 回 = 味方。
  自分以外の生きているポケモンが 1 匹だけなら、対象を選ぶ画面は出ない（HandleInputChooseMove）
- 相手 2 匹・相手と味方（なみのり以外の じしん など）・自分 の技は対象を選ばない
- ダブルバトルの手持ち画面は 2 匹並び（左に 2 つ、右に 4 つ）。開いたときのカーソルは 1 番目
"""
import time

from battle.brain import load_party, move_cursor_presses, pick_move, uid_of
from battle.data import moves as moves_data
from recognition import battle as rb

SELECT_TARGET = "MOVE_TARGET_SELECTED"
ALLY_HIT = ("MOVE_TARGET_FOES_AND_ALLY",)       # 味方にも当たる技（じしん など）。ダブルでは使わない
WHO_WAIT = 8                                    # 「〜は どうする?」の新しい文を待つ回数（0.2 秒ずつ）


def reset(ctx):
    ctx.double = False
    ctx.d_last_t = 0.0
    ctx.d_last_pos = None
    ctx.d_wait = 0
    ctx.d_opp = {}
    ctx.d_turn = 0


def field_order(r, ctx):
    """戦闘中の手持ち画面の並び（[0] が自分の左、[1] が自分の右）"""
    order = r._battle_order(ctx)
    if not order:
        order = [uid_of(p) for p in load_party()]
    return order


def menu_name(r, frame=None):
    """いま画面に出ている「〜は どうする?」の〜（手持ちの uid）。読めなければ None。
    文の見張りは同じ文が続くと新しい文として確定しないので（2026-12-10 入れ替えが効かず同じ「バタフリーは どうする?」に戻ったのを
    読めないとして右とみなし、バタフリーで右の技を選んだ）、画面をじかに読む"""
    from recognition import ocr, text_events
    try:
        f = frame if frame is not None else r.src.frame()
        txt, conf = ocr.read_text(f, "battle_menu")[:2]
    except Exception:
        return None
    if conf < 0.8:
        return None
    for e in text_events.parse(txt):
        if e.get("type") == "what_do" and e.get("species"):
            return r._resolve(e["species"])
    return None


def _who(r, ctx, fld, order):
    """いま行動を選んでいる自分のポケモンの位置（"L"/"R"）。新しい「〜は どうする?」の文が来るまで待つ。
    戻り値 None は「まだ待つ」"""
    me = fld["me"]
    t = getattr(ctx, "what_do_mt", 0.0) or 0.0
    if t > ctx.d_last_t and ctx.active in order[:2]:
        ctx.d_wait = 0
        return "L" if order.index(ctx.active) == 0 else "R"
    if ctx.d_wait < WHO_WAIT:
        ctx.d_wait += 1
        return None
    ctx.d_wait = 0
    from controller.runner import Stop
    who = None if r.dry_run else menu_name(r)
    if who is not None:
        if who in order[:2]:
            pos = "L" if order.index(who) == 0 else "R"
            r.log(f"  ダブル: 画面の「{who} は どうする?」から {pos} の番")
            return pos
        raise Stop(f"ダブル: 「{who} は どうする?」だが、場にいるはずの 2 匹（{order[:2]}）に入っていない（入れ替えが効いていない?）。止まる")
    if not r.dry_run:
        raise Stop("ダブル: 「〜は どうする?」の文が読めず、どちらの番か分からない。止まる")
    # 試しの動き（画面なし）: 選んだ順で決める（左を選んだ直後なら右。それ以外は左。いない側は飛ばす）
    if ctx.d_last_pos == "L" and time.monotonic() - ctx.d_last_t < 8 and me["R"]["present"]:
        pos = "R"
    else:
        pos = "L" if me["L"]["present"] else "R"
    r.log(f"  ダブル: 「〜は どうする?」の文が読めない。選ぶ順から {pos} とみなす")
    return pos


def _opp_info(r, ctx, fld, pos):
    """相手（pos）の種類・レベル・技など。読めなければ None"""
    gba = r.last_gba
    nm = rb.double_opp_name(gba, pos)
    lv = rb.double_opp_level(gba, pos)
    lv = lv[0] if lv and lv[1] >= 0.9 else None
    if not nm:
        prev = ctx.d_opp.get(pos)
        return prev
    info = {"species": nm["species"], "level": lv, "hp": fld["opp"][pos]["hp"]}
    try:
        from battle import trainers
        mid = r.pos[0] if r.pos else r.home_map
        seen = tuple(v["species"] for v in ctx.d_opp.values() if v)
        g = trainers.guess_mon(mid, nm["species"], seen=seen, trainer=getattr(r, "trainer_hint", None), level=lv)
        if g:
            info.update(level=lv or g["level"], moves=g["moves"],
                        ivs={k: g["iv"] for k in ("HP", "Attack", "Defense", "Speed", "SpAttack", "SpDefense")},
                        trainer=g["trainer"])
    except Exception as e:
        r.log(f"  ダブル: トレーナーのデータを読めない: {e!r}")
    ctx.d_opp[pos] = info
    return info


def pick(r, ctx, fld, pos, uid, order):
    """既定の行動: 相手それぞれに pick_move を当て、倒すまでのターンがいちばん短い相手と技。
    戻り値 {"move_idx", "move", "target"("L"/"R"/None), "est"} か None"""
    party = load_party()
    k = next((i for i, p in enumerate(party) if uid_of(p) == uid), None)
    if k is None:
        return None
    mv_tab = moves_data()
    pp = list(r.pp.get(uid) or [None] * 4)
    pp += [None] * (4 - len(pp))
    for i, m in enumerate(party[k].get("moves") or []):
        if (mv_tab.get(m) or {}).get("target") in ALLY_HIT:
            pp[i] = 0           # 味方にも当たる技は選ばない
    mid = r.pos[0] if r.pos else r.home_map
    best = None
    for op in ("L", "R"):
        if not fld["opp"][op]["present"]:
            continue
        info = _opp_info(r, ctx, fld, op)
        if not info:
            continue
        idx, mv, est = pick_move(party, info["species"], mid, lead=k, opp_hp_frac=info["hp"] or 1.0, pp=pp,
                                 opp_level=info.get("level"), opp_moves=info.get("moves"), opp_ivs=info.get("ivs"))
        if not mv:
            continue
        turns = est.get("turns") or 99
        key = (turns, info["hp"] or 1.0)
        if best is None or key < best[0]:
            best = (key, {"move_idx": idx, "move": mv, "target": op, "est": est, "opp": info["species"]})
    return best[1] if best else None


def target_presses(r, fld, pos, move, target):
    """技を選んだあとの対象の選び方。対象を選ぶ画面が出ないなら []、出るなら押すキー（最後の A を含む）"""
    tgt = (moves_data().get(move) or {}).get("target")
    if tgt != SELECT_TARGET:
        return []
    ally = "R" if pos == "L" else "L"
    others = sum(1 for v in fld["opp"].values() if v["present"]) + (1 if fld["me"][ally]["present"] else 0)
    if others <= 1:
        return []
    keys = []
    first = "L" if fld["opp"]["L"]["present"] else "R"
    if target == "ally":
        keys = ["RIGHT"]
    elif target in ("L", "R") and target != first:
        keys = ["LEFT"]
    return keys + ["A"]


def menu(r, ctx, fld):
    """battle_menu（「〜は どうする?」）で 1 匹分の行動を選ぶ"""
    if not getattr(ctx, "double", False):
        ctx.double = True
        order = field_order(r, ctx)
        r.log(f"  ダブルバトル（自分の左 {order[0]}・右 {order[1] if len(order) > 1 else '-'}）")
    order = field_order(r, ctx)
    # 場の HP を記録する
    for i, p in enumerate(("L", "R")):
        v = fld["me"][p]
        if v["present"] and v["hp"] is not None and i < len(order):
            r.member_hp[order[i]] = v["hp"]
    pos = _who(r, ctx, fld, order)
    if pos is None:
        r.sleep(0.2)
        return
    if pos == "R" and len(order) < 2:
        pos = "L"
    uid = order[0 if pos == "L" else 1]
    ctx.active = uid
    if pos == "L" or not fld["me"]["L"]["present"]:
        ctx.d_turn += 1
    act = None
    script = getattr(r, "double_script", None)
    if script:
        try:
            act = script(r, ctx, fld, pos, uid, order)
        except Exception as e:
            r.log(f"  ダブル: 決めた手順の呼び出しに失敗: {e!r}")
            raise
    if act is None:
        act = pick(r, ctx, fld, pos, uid, order)
    if act is None:
        act = {"move_idx": r._blind_move_index(), "move": None, "target": None}
        r.log(f"  ダブル: 相手が分からないので、威力の高い技（{act['move_idx'] + 1} 番目）を出す")
    ctx.d_last_pos = pos
    if "switch" in act:
        do_switch(r, ctx, pos, act["switch"], order, why=act.get("why", ""))
    else:
        do_move(r, ctx, fld, pos, uid, act)


def do_move(r, ctx, fld, pos, uid, act):
    idx, mv = act["move_idx"], act.get("move")
    tgt = act.get("target")
    keys = target_presses(r, fld, pos, mv, tgt) if mv else []
    est = act.get("est") or {}
    r.log(f"  ダブル: {pos} の {uid} → {mv or (str(idx + 1) + ' 番目の技')}"
          + (f"（相手 {tgt}" + (f" {act.get('opp')}" if act.get("opp") else "") + "）" if tgt else "")
          + (f"・倒すまで {est.get('turns')} ターン・命中 {est.get('acc')}" if est else "")
          + (f"・対象を選ぶ {keys[:-1] or '既定'}" if keys else "")
          + (f"・{act['why']}" if act.get("why") else ""))
    r.press("UP")
    r.press("LEFT")
    r.press("A")            # たたかう
    for b in move_cursor_presses(idx):
        r.press(b)
    if not keys:
        ctx.d_last_t = time.monotonic()     # この A で次の「〜は どうする?」に替わる。これより後に見えた文が次の 1 匹
    r.press("A")            # 技
    if keys:
        r.sleep(0.4)        # 対象を選ぶ画面に替わるのを待つ
        for b in keys:
            if b == "A":
                ctx.d_last_t = time.monotonic()
            r.press(b)
            r.sleep(0.15)
    r._use_pp(uid, idx)


def do_switch(r, ctx, pos, k, order, why=""):
    """戦闘コマンド → ポケモン → 2 匹並びの手持ち画面で k 番目 → いれかえる。並びの記録も直す"""
    r.log(f"  ダブル: {pos} の {order[0 if pos == 'L' else 1]} を {order[k]}（{k} 番目）に入れ替える" + (f"（{why}）" if why else ""))
    from recognition import menus, ocr
    from recognition.localize import to_gba
    from controller.runner import Stop
    r.press("UP")
    r.press("LEFT")
    r.press("DOWN")
    r.press("A")            # ポケモン
    if r.dry_run:
        r.sleep(1.2)
        for _ in range(k):
            r.press("DOWN")
        r.press("A")
        r.press("A")
    else:
        def ps():
            return menus.party_screen(ocr.sample_gba(r.src.frame(), off=(0, 0)))
        t0 = time.monotonic()
        s = None
        while time.monotonic() - t0 < 4.0 and not s:
            s = ps()
            if not s:
                time.sleep(0.15)
        if not s:
            raise Stop("ダブル: 入れ替えの手持ち画面が開かない")
        if s.get("layout") != "double":
            r.log(f"  ダブル: 手持ち画面が 2 匹並びに見えない（{s.get('layout')}）")
        for _ in range(k + 3):
            if s and s["selected"] == k:
                break
            r.press("DOWN")
            r.sleep(0.3)
            s = ps()
        if not s or s["selected"] != k:
            raise Stop(f"ダブル: 手持ち画面でカーソルを {k} 番目に合わせられない（{s and s['selected']}）")
        r.sleep(0.35)
        s = ps()
        if not s or s["selected"] != k:
            raise Stop(f"ダブル: 手持ち画面のカーソルが {k} 番目に留まらない（{s and s['selected']}）")
        r.press("A")
        sub = None
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.0 and not sub:
            sub = menus.party_submenu(to_gba(r.src.frame()))
            if not sub:
                time.sleep(0.15)
        if not sub or sub["cursor_text"] != "いれかえる":
            raise Stop(f"ダブル: 小メニューのカーソルが「いれかえる」でない（{sub and sub['items']}）")
        ctx.d_last_t = time.monotonic()
        r.press("A")
        r.sleep(1.0)
        # 入れ替えが効いたか: 手持ち画面が閉じ、同じポケモンの「どうする?」に戻っていないこと
        # （2026-12-10 実機で、いれかえる を押したのに同じ「バタフリーは どうする?」に戻り、入れ替えたつもりで進んだ）
        old = order[0 if pos == "L" else 1]
        t0 = time.monotonic()
        while time.monotonic() - t0 < 4.0:
            f = r.src.frame()
            if menus.party_screen(ocr.sample_gba(f, off=(0, 0))):
                time.sleep(0.2)
                continue
            if menu_name(r, f) == old:
                raise Stop(f"ダブル: いれかえる を押したが、また「{old} は どうする?」に戻った（入れ替えが効いていない）。止まる")
            break
        else:
            raise Stop("ダブル: いれかえる を押したあと、手持ち画面が閉じない。止まる")
    ctx.d_last_t = ctx.d_last_t if not r.dry_run else time.monotonic()
    i = 0 if pos == "L" else 1
    o = list(order)
    o[i], o[k] = o[k], o[i]
    ctx.order = o
    ctx.switched = True
    ctx.switch_mt = time.monotonic()


def send_out(r, ctx, ps):
    """ダブルで自分のポケモンが倒れ、手持ち画面（2 匹並び）が開いた。倒れた側に控えを出す。出せたら True"""
    from recognition import menus, ocr
    from recognition.localize import to_gba
    from controller.runner import Stop
    order = field_order(r, ctx)
    slots = ps["slots"]
    # 倒れた側: 左（1 番目）が HP 0 なら左（ゲームは左から聞く）
    fpos = 0 if slots[0].get("present") and (slots[0].get("hp_frac") or 0) == 0 else 1
    fainted = order[fpos] if fpos < len(order) else None
    if fainted:
        r.member_hp[fainted] = 0.0
    party = {uid_of(p): p for p in load_party()}
    main = r._main()
    cands = []
    for k in range(2, min(6, len(order))):
        sl = slots[k] if k < len(slots) else {}
        h = sl.get("hp_frac")
        if not sl.get("present") or not h:
            continue
        cands.append((k, h))
    if not cands:
        raise Stop("ダブル: 倒れたあとに出せる控えが手持ち画面に見えない。止まる")
    good = [c for c in cands if c[1] >= 0.5]
    pool = good or cands
    pick_ = next((c for c in pool if order[c[0]] == main), None) or \
        max(pool, key=lambda c: ((party.get(order[c[0]]) or {}).get("level") or 0, c[1]))
    k = pick_[0]
    r.log(f"  ダブル: {'左' if fpos == 0 else '右'} の {fainted} が倒れた。{order[k]}（{k} 番目、HP {pick_[1]:.0%}）を出す")

    def cur():
        return menus.party_screen(ocr.sample_gba(r.src.frame(), off=(0, 0)))
    s = ps
    for _ in range(k + 3):
        if s and s["selected"] == k:
            break
        r.press("DOWN")
        r.sleep(0.3)
        s = cur()
    if not s or s["selected"] != k:
        raise Stop(f"ダブル: 倒れたあとの手持ち画面でカーソルを {k} 番目に合わせられない（{s and s['selected']}）")
    r.press("A")
    sub = None
    t0 = time.monotonic()
    while time.monotonic() - t0 < 2.0 and not sub:
        sub = menus.party_submenu(to_gba(r.src.frame()))
        if not sub:
            time.sleep(0.15)
    if not sub or sub["cursor_text"] not in ("たたかわせる", "いれかえる"):
        raise Stop(f"ダブル: 倒れたあとの小メニューのカーソルが「たたかわせる」でない（{sub and sub['items']}）")
    r.press("A")
    r.sleep(1.0)
    o = list(order)
    o[fpos], o[k] = o[k], o[fpos]
    ctx.order = o
    ctx.switched = True
    if ctx.seen is not None:
        ctx.seen.add(order[k])
    return True
