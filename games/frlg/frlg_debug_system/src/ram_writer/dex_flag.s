@ dex_flag — 図鑑の「見た」「捕まえた」の旗を 4 か所まとめて立てる。
@ RamScript の callasm から呼ぶ。外から渡す値:
@   OFF（(種族番号-1)/8 のバイト位置）, BIT（1 << ((種族番号-1)%8)）,
@   SB1PTR, SB2PTR, OWNED（SB2 から 捕まえた）, SEEN（SB2 から 見た）,
@   SEEN1, SEEN2（SB1 から 見たの控え）, WANT_OWNED（0 なら「見た」だけ）, MARK
@ 結果: MARK に立てた数（0〜4）を書く。
    .syntax unified
    .thumb
    .text
    .align 2
    .global dex_flag
dex_flag:
    push {r4-r7, lr}
    ldr r0, =SB1PTR
    ldr r6, [r0]                  @ r6 = SaveBlock1
    ldr r0, =SB2PTR
    ldr r7, [r0]                  @ r7 = SaveBlock2
    cmp r6, #0
    beq 9f
    cmp r7, #0
    beq 9f
    movs r4, #0                   @ 立てた数
    ldr r5, =BIT

    ldr r0, =WANT_OWNED
    cmp r0, #0
    beq 1f
    ldr r0, =OWNED
    adds r0, r7, r0
    bl set_bit
1:  ldr r0, =SEEN
    adds r0, r7, r0
    bl set_bit
    ldr r0, =SEEN1
    adds r0, r6, r0
    bl set_bit
    ldr r0, =SEEN2
    adds r0, r6, r0
    bl set_bit
    b 8f
9:  movs r4, #0
8:  ldr r0, =MARK
    str r4, [r0]
    movs r0, #0
    pop {r4-r7, pc}

@ r0 = 旗の並びの先頭。OFF を足した 1 バイトに BIT を立てる。立てたら r4 を 1 増やす。
set_bit:
    ldr r1, =OFF
    adds r0, r0, r1
    ldrb r1, [r0]
    tst r1, r5
    bne 1f
    orrs r1, r5
    strb r1, [r0]
    adds r4, #1
1:  bx lr
    .align 2
    .pool
