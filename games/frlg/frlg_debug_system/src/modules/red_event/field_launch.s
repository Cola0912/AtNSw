@ 初代レッド戦: フィールドの処理（SaveBlock1 の中の field_red.s）を毎フレーム呼ぶ入口
@
@ gIntrTable の VBlank の口につなぎ、終わったら saved（元の口）へそのまま飛ぶ。
@ - gMain.vblankCallback が 0 の間は何もしない（SaveBlock を動かしている最中。MoveSaveBlocks_ResetHeap が 0 にする）
@ - gSaveBlock1Ptr + FIELD_OFF の目印が 'RF' 版 1 のときだけ、+4 を呼ぶ（r0 = 塊の頭）
@ 置き場は組むときに決める（実機・エミュとも 0x0203A900。区画 C は stage1 と重なるので使わない。gSaveDataBuffer の中なので、レポートを書くと上書きされる）。
@ そこで次のときは、口を saved に戻して自分で外れる（そのあとはレポートを書いても安全。ユーザー「セーブデータが壊れなければ良い」2026-12-14）:
@ - レポートの画面が開いた（sStartMenuCallback が StartCB_Save1・StartCB_Save2。実際に書くのは何十フレームもあと）
@ - 一度自宅 2 階（HOME_MAP）に入ったあと、2 階から出た（勝って階段を降りた・負けて最後に回復した所へ戻った）

    .equ GMAIN,      0x030022E0
    .equ SB1PTR,     0x03004238
    .equ INTR_VBLANK, 0x03002740
    .equ START_CB,   0x02037020     @ sStartMenuCallback（StartMenuSaveCallback 0x080724A1 の literal。表 0x08364C24 の 5 番目）
    .equ SAVE1,      0x0807255D     @ StartCB_Save1
    .equ SAVE2,      0x08072581     @ StartCB_Save2（StartCB_Save1 の literal）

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
    ldr     r0, =START_CB
    ldr     r0, [r0]
    ldr     r1, =SAVE1
    cmp     r0, r1
    beq     8f
    ldr     r1, =SAVE2
    cmp     r0, r1
    beq     8f
    ldr     r0, =SB1PTR
    ldr     r0, [r0]
    ldrh    r1, [r0, #4]                @ location.mapGroup・mapNum
    ldr     r2, =HOME_MAP
    cmp     r1, r2
    bne     1f
    movs    r1, #1
    ldr     r2, =entered
    str     r1, [r2]
    b       2f
1:  ldr     r2, =entered
    ldr     r1, [r2]
    cmp     r1, #0
    bne     8f
2:  ldr     r1, =FIELD_OFF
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
    b       9f
8:  ldr     r0, saved                   @ 外れる
    ldr     r1, =INTR_VBLANK
    str     r0, [r1]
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
entered: .word 0                        @ 自宅 2 階に入ったら 1
