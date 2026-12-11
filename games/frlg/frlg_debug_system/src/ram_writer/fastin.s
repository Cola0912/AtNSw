@ fastin — PC から 1 フレームに 1 バイト受け取る高速入力モジュール（Phase 8-3）
@
@ hexpad v2 のコマンド 08（呼ぶ）から呼ぶ。位置に依存しない。
@ 外から渡す値（--defsym）: ReadKeys, GMAIN
@
@ 入力（v2 のコマンド 08 が入力欄の 16 バイトを r0〜r3 に入れて呼ぶ）
@   r0 = 書き込み先（0x02xxxxxx / 0x03xxxxxx）
@   r1 = 受け取るバイト数（1〜65535）
@   r2 = 待つフレーム数の上限（0 なら 3600 = 約 60 秒）
@   r3 = 使わない
@ 戻り r0 = 受け取ったバイト数（足りないまま終わったら、そこまでの数）
@
@ 仕組み（v2 の「十字キーを離してから次」を無くして倍速にする）
@   START を**位相ビット**として使う。START の状態が前のフレームと変われば、新しい 1 バイトの合図。
@   十字キーを離す必要がないので、1 バイトあたり 1〜2 フレームまで詰められる。
@     バイト = 方向<<5 | A | B<<1 | R<<2 | L<<3 | SELECT<<4
@     方向: ↑0 ↗1 →2 ↘3 ↓4 ↙5 ←6 ↖7（8 方向 × 32 = ちょうど 256 通り）
@   方向が無い・逆向きで打ち消されたときは、データとして取らずに位相だけ合わせる（同期のすき間に使える）。
@   取りこぼしの検出は PC 側で行う: 受け取った数（戻り値）と、v2 のコマンド 07（FNV-1a）で突き合わせる。
@
@ 守っていること
@   書き込み先は 0x02xxxxxx / 0x03xxxxxx だけ（始めと終わりの両方を見る）。外なら 0 を返して何もしない。
@   自分自身（このコード）と重なる書き込みは、呼ぶ側で避ける。

    .syntax unified
    .thumb
    .section .text
    .align 2
    .global fastin
fastin:
    push {r4-r7, lr}
    @ --- 引数の検査 ---
    cmp r1, #0
    beq bad
    lsrs r3, r0, #24              @ 先頭の上位 8 ビット
    subs r3, #2
    cmp r3, #1
    bhi bad                       @ 0x02・0x03 以外は断る
    adds r3, r0, r1
    subs r3, #1
    lsrs r3, r3, #24              @ 最後のバイトの上位 8 ビット
    subs r3, #2
    cmp r3, #1
    bhi bad
    cmp r2, #0
    bne 1f
    ldr r2, =3600
1:
    movs r4, r0                   @ r4: 書き込み先
    movs r5, r1                   @ r5: 残り
    movs r6, r2                   @ r6: 残りフレーム
    push {r0}                     @ 先頭を覚えておく（戻り値の計算用）
    @ --- 始まりの同期: 呼んだときのキー（コマンド 08 の押し）が離れるまで待つ ---
sync:
    svc 5
    ldr r3, =ReadKeys
    bl callr3
    ldr r3, =GMAIN
    ldrh r3, [r3, #0x2C]
    lsls r0, r3, #24
    lsrs r0, r0, #28              @ 十字キー
    beq 1f                        @ 全部離れた → 本番へ
    subs r6, #1
    bne sync
    b done                        @ 離れないまま時間切れ
1:  movs r7, #8
    ands r7, r3                   @ r7: 位相（いまの START の状態）

loop:
    svc 5                         @ VBlankIntrWait（v2 と同じ待ち方）
    ldr r3, =ReadKeys
    bl callr3
    ldr r3, =GMAIN
    ldrh r3, [r3, #0x2C]          @ heldKeys
    lsls r0, r3, #24
    lsrs r0, r0, #28              @ 十字キーの 4 ビット
    adr r1, dirtab
    ldrb r0, [r1, r0]
    cmp r0, #8
    bhs next                      @ 方向が無い・逆向き → このフレームは丸ごと無視（位相も触らない）
    movs r1, #8                   @ START = ビット 3
    ands r1, r3
    cmp r1, r7
    beq next                      @ 位相が変わっていない → まだ同じバイト
    movs r7, r1                   @ 位相を覚える
    lsls r0, r0, #5               @ 方向 → ビット 5〜7
    movs r1, #3
    ands r1, r3                   @ A, B → ビット 0, 1
    orrs r0, r1
    lsrs r1, r3, #6
    movs r2, #0x0C
    ands r1, r2                   @ R(ビット 8)→2, L(ビット 9)→3
    orrs r0, r1
    movs r1, #4
    ands r1, r3
    lsls r1, r1, #2               @ SELECT(ビット 2) → ビット 4
    orrs r0, r1
    strb r0, [r4]
    adds r4, #1
    subs r5, #1
    beq done
next:
    subs r6, #1
    bne loop

done:
    pop {r0}
    subs r0, r4, r0               @ 受け取ったバイト数
    pop {r4-r7, pc}

bad:
    movs r0, #0
    pop {r4-r7, pc}

callr3:
    bx r3

    .align 2
@ 十字キーの 4 ビット（→1 ←2 ↑4 ↓8）→ 方向 0〜7。無い・逆向きは 0xFF
dirtab: .byte 0xFF, 2, 6, 0xFF, 0, 1, 7, 0xFF, 4, 3, 5, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF
    .align 2
    .global fastin_end
fastin_end:
