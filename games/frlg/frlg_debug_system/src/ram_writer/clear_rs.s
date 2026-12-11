@ clear_rs — RamScript の検査値と見出しを消して、同じ NPC が二度と自作スクリプトを
@ 走らせないようにする。callasm の並びの最後に置く（走っている最中の本体 +0x3624 以降は触らない）。
@ 外から渡す値: SB1PTR, OFF_SUM（SaveBlock1 から 0x361C）
    .syntax unified
    .thumb
    .text
    .align 2
    .global clear_rs
clear_rs:
    ldr r0, =SB1PTR
    ldr r0, [r0]
    cmp r0, #0
    beq 1f
    ldr r1, =OFF_SUM
    adds r0, r0, r1
    movs r1, #0
    str r1, [r0]                  @ 検査値 4 バイト
    str r1, [r0, #4]              @ 目印 0x33・マップ組・マップ番号・NPC 番号
1:  movs r0, #0
    bx lr
    .align 2
    .pool
