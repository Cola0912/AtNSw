@ 初代レッド戦: フィールドの処理（SaveBlock1 の中の field_red.s）を毎フレーム呼ぶ入口
@
@ gIntrTable の VBlank の口につなぎ、終わったら saved（元の口）へそのまま飛ぶ。
@ - gMain.vblankCallback が 0 の間は何もしない（SaveBlock を動かしている最中。MoveSaveBlocks_ResetHeap が 0 にする）
@ - gSaveBlock1Ptr + FIELD_OFF の目印が 'RF' 版 1 のときだけ、+4 を呼ぶ（r0 = 塊の頭）
@ 置き場（LAUNCH_BASE）は組むときに決める（エミュの試験では EWRAM、実機では IWRAM の消えない所）。

    .equ GMAIN,      0x030022E0
    .equ SB1PTR,     0x03004238

    .syntax unified
    .thumb
    .text
    .align 2
    .global launch
launch:
    push    {r4, lr}
    ldr     r0, =GMAIN
    ldr     r0, [r0, #0x0C]             @ vblankCallback
    cmp     r0, #0
    beq     9f
    ldr     r0, =SB1PTR
    ldr     r0, [r0]
    ldr     r1, =FIELD_OFF
    adds    r0, r0, r1
    ldrh    r1, [r0]
    ldr     r2, =0x4652                 @ 'RF'
    cmp     r1, r2
    bne     9f
    ldrb    r1, [r0, #2]
    cmp     r1, #1
    bne     9f
    adds    r1, r0, #5                  @ field_tick（Thumb）
    bl      call_r1
9:  ldr     r0, saved
    pop     {r4}
    pop     {r3}
    mov     lr, r3
    bx      r0
call_r1:
    bx      r1
    .align 2
    .pool
    .global saved
saved:  .word 0
