@ 初代レッド戦: 戦闘の間だけ動く常駐コード（EWRAM の HOOK_BASE に写して使う）
@
@ 入れ方（red_battle.s が StartSpecialBattle のあとに行う）:
@   いまの VBlank の口（gIntrTable の VBlank、INTR_VBLANK）の値を saved に覚え、口を hook_vblank に替える。
@   すでに入っていたら、先に口を saved に戻してから写し直す（写している途中で呼ばれないように）。
@
@ hook_vblank（毎フレーム、割り込みの中）:
@   - gMain.callback1 が BattleMainCB1 なら、battle_cb1 に差し替える（戦闘が始まった印 state = 1）
@   - state = 1 のあとフィールド（CB1_Overworld）に戻ったら、口を saved に戻して外れる
@   - 戦闘が始まらないまま 1200 フレーム（20 秒）たったら外れる（何かで戦闘に入れなかったとき）
@   - 最後に saved（元の VBlank 処理、または B+SELECT の常駐）へそのまま飛ぶ
@
@ battle_cb1（戦闘中の gMain.callback1）:
@   BattleMainCB1 を呼んだあと、gDisplayedStringBattle の中の KEY（「しゅじんこう」）を REPL（「モノクロ」）に置き換える。
@   戦闘の文章は callback1 の中で作られ、callback2 の RunTextPrinters で 1 文字ずつ描かれる。
@   その間に置き換えるので、元の肩書きが画面に出ることはない。
@
@ 番地（switch_jp_fr。docs/red_event_research.md）
    .equ GMAIN,        0x030022E0   @ gMain（+0 が callback1）
    .equ INTR_VBLANK,  0x03002740   @ gIntrTable の VBlank の口（docs/resident_hook.md）
    .equ BATTLE_CB1,   0x080153B9   @ BattleMainCB1（Thumb）
    .equ FIELD_CB1,    0x08059605   @ CB1_Overworld
    .equ DISP_STR,     0x020228F8   @ gDisplayedStringBattle
    .equ STR_MAX,      300
    .equ GIVE_UP,      1200
@ --defsym: なし（KEY・REPL は末尾の表に組み立ての道具が書き込む）

    .syntax unified
    .thumb
    .text
    .align 2
    .global hook_vblank
hook_vblank:
    push    {r4, lr}
    ldr     r0, =GMAIN
    ldr     r1, [r0]                    @ callback1
    ldr     r2, =BATTLE_CB1
    cmp     r1, r2
    bne     1f
    ldr     r2, =battle_cb1 + 1
    str     r2, [r0]                    @ 次のフレームから battle_cb1 が呼ばれる
    ldr     r2, =state
    movs    r3, #1
    str     r3, [r2]
    b       9f
1:  ldr     r2, =battle_cb1 + 1
    cmp     r1, r2
    beq     9f                          @ 戦闘中
    ldr     r2, =state
    ldr     r3, [r2]
    cmp     r3, #0
    beq     2f
    ldr     r2, =FIELD_CB1              @ 戦闘のあと、フィールドに戻ったら外れる
    cmp     r1, r2
    bne     9f
    b       8f
2:  ldr     r2, =count                  @ まだ戦闘が始まっていない
    ldr     r3, [r2]
    adds    r3, #1
    str     r3, [r2]
    ldr     r2, =GIVE_UP
    cmp     r3, r2
    blo     9f
8:  ldr     r0, =saved                  @ 外れる: 口を元に戻す
    ldr     r0, [r0]
    ldr     r1, =INTR_VBLANK
    str     r0, [r1]
9:  ldr     r0, =saved
    ldr     r0, [r0]
    pop     {r4}
    pop     {r3}
    mov     lr, r3                      @ 呼び元（IntrMain、ARM）へは saved の処理が bx lr で戻る
    bx      r0

    .align 2
battle_cb1:
    push    {r4-r7, lr}
    ldr     r0, =BATTLE_CB1
    bl      call_r0
    @ r4 = 文字列の今の位置、r5 = KEY、r6 = 残りの回数
    ldr     r4, =DISP_STR
    ldr     r6, =STR_MAX
10: ldrb    r0, [r4]
    cmp     r0, #0xFF
    beq     19f
    @ KEY と比べる
    adr     r5, key_len
    ldrb    r1, [r5]                    @ KEY の長さ
    adds    r5, #2                      @ KEY の中身
    movs    r2, #0
11: ldrb    r3, [r4, r2]
    ldrb    r7, [r5, r2]
    cmp     r3, r7
    bne     18f
    adds    r2, #1
    cmp     r2, r1
    blo     11b
    @ 一致: REPL を書き、後ろを (KEY の長さ - REPL の長さ) だけ前へ詰める（0xFF まで）
    adr     r5, key_len
    ldrb    r2, [r5, #1]                @ REPL の長さ
    adds    r5, #2
    adds    r5, r5, r1                  @ REPL の中身（KEY の直後）
    movs    r3, #0
12: ldrb    r7, [r5, r3]
    strb    r7, [r4, r3]
    adds    r3, #1
    cmp     r3, r2
    blo     12b
    adds    r0, r4, r2                  @ 書き先
    adds    r3, r4, r1                  @ 読み元
13: ldrb    r7, [r3]
    strb    r7, [r0]
    adds    r3, #1
    adds    r0, #1
    cmp     r7, #0xFF
    bne     13b
    adds    r4, r4, r2                  @ 置き換えた後ろから続ける
    b       10b
18: adds    r4, #1
    subs    r6, #1
    bne     10b
19: pop     {r4-r7}
    pop     {r0}
    bx      r0

call_r0:
    bx      r0

    .align 2
    .pool
    .align 2
saved:  .word 0
state:  .word 0
count:  .word 0
@ 組み立ての道具が書き込む表: 長さ 2 バイト（KEY・REPL）＋ KEY ＋ REPL（REPL は KEY 以下の長さ）
    .global key_len
key_len:
    .byte 0, 0
    .space 30
