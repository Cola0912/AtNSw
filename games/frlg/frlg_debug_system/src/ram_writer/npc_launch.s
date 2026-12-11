@ NPC から呼ばれる飛び台（RamScript の callasm の相手）。区画 D（0x0203A700）に置く。
@ 組み立て時に渡す値: MARK（印を書く番地）, SB2PTR, STAGE1_OFF
@ LAUNCH を定義すると、印を書いたあとセーブの中の stage1 を呼ぶ（＝ NPC が起動ボタンになる）。
    .syntax unified
    .thumb
    .text
    .align 2
    .global npc_launch
npc_launch:
    push {r4, lr}
    ldr r0, =MARK
    movs r1, #0x5A
    strb r1, [r0]
.ifdef LAUNCH
    ldr r0, =SB2PTR
    ldr r0, [r0]
    ldr r1, =STAGE1_OFF
    adds r0, r0, r1
    ldrb r1, [r0, #1]
    cmp r1, #0xB5                 @ 先頭が push（F0 B5）でなければ呼ばない
    bne 1f
    adds r0, #1                   @ Thumb
    movs r3, r0
    bl callr3
1:
.endif
    movs r0, #0
    pop {r4, pc}

callr3:
    bx r3
    .align 2
    .pool
    .global npc_launch_end
npc_launch_end:
