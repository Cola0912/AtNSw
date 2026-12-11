@ gift_mon — 用意しておいた 80 バイトのポケモンを、パソコンの箱の空き枠に入れる。
@ RamScript の callasm から呼ぶ。外から渡す値: SRC（80 バイトの置き場）, BOX_OFF（(箱-1)*30*80）,
@ STORAGE_PTR（0x03004240）, MARK（結果を書く所）
@ 結果: MARK に 枠番号(1〜30) を書く。空きが無ければ 0。
    .syntax unified
    .thumb
    .text
    .align 2
    .global gift_mon
gift_mon:
    push {r4-r7, lr}
    ldr r0, =STORAGE_PTR
    ldr r0, [r0]
    cmp r0, #0
    beq 9f
    adds r0, #4
    ldr r1, =BOX_OFF
    adds r4, r0, r1               @ r4 = 箱の先頭
    movs r5, #0                   @ 枠の番号（0 から）
1:  cmp r5, #30
    bhs 9f
    @ --- 80 バイトが全部 0 か ---
    movs r2, #0
    movs r6, #0
2:  ldr r3, [r4, r2]
    orrs r6, r3
    adds r2, #4
    cmp r2, #80
    blo 2b
    cmp r6, #0
    beq 3f                        @ 空いていた
    adds r4, #80
    adds r5, #1
    b 1b
3:  @ --- 写す ---
    ldr r0, =SRC
    movs r2, #0
4:  ldr r3, [r0, r2]
    str r3, [r4, r2]
    adds r2, #4
    cmp r2, #80
    blo 4b
    adds r5, #1                   @ 1 から数えた枠番号
    b 8f
9:  movs r5, #0
8:  ldr r0, =MARK
    str r5, [r0]
    movs r0, #0
    pop {r4-r7, pc}
    .align 2
    .pool
