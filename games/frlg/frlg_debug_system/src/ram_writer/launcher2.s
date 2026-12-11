@ launcher2 — 常駐（resident）を入れてから hexpad v2 を開く飛び台（SB2+0xE18 に置く）
@
@ 簡易版エディタの SELECT（ボックス 14 の名前が指す飛び先）から呼ばれる。
@   1. gIntrTable[4]（VBlank の口）が元の値（ORIG_VBLANK）のときだけ、セーブの中の常駐コード
@      （SB2+PAY_OFF、RES_LEN バイト）を RES_BASE に写し、gIntrTable[4] を RES_BASE+1（Thumb）にする。
@      すでに常駐が入っているときも、知らないものが入っているときも、値が違うので触らない。
@   2. gSaveBlock1Ptr から SB1+V2_OFF を求め、先頭が push {r4-r7, lr}（F0 B5）なら、そこへ飛ぶ。
@      違えば何もせず r0=0 で戻る（RamScript が消されたとき）。
@
@ lr は触らない（bl を使わない）ので、v2 は呼び出し元へそのまま戻る。
    .syntax unified
    .thumb
    .text
    .global launch2
launch2:
    push {r4-r6}
    ldr r0, =VBLANK_SLOT
    ldr r1, [r0]
    ldr r3, =ORIG_VBLANK
    cmp r1, r3
    bne 2f
    ldr r4, =SB2PTR
    ldr r4, [r4]
    ldr r5, =PAY_OFF
    adds r4, r4, r5                   @ 写し元 = SB2 + PAY_OFF
    ldr r2, =RES_BASE + 1
    subs r5, r2, #1                   @ 写し先 = RES_BASE
    movs r6, #RES_LEN / 4
1:  ldmia r4!, {r3}
    stmia r5!, {r3}
    subs r6, #1
    bne 1b
    str r2, [r0]                      @ gIntrTable[4] = RES_BASE + 1
2:  ldr r0, =SB1PTR
    ldr r0, [r0]
    ldr r1, =V2_OFF
    adds r0, r0, r1
    ldrb r1, [r0, #1]
    cmp r1, #0xB5
    bne 3f
    adds r0, #1
    pop {r4-r6}
    bx r0                             @ v2 へ（lr はそのまま）
3:  movs r0, #0
    pop {r4-r6}
    bx lr
    .align 2
    .ltorg
