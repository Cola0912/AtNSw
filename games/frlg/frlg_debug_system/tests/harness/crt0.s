@ 試験用 ROM の入口（自作）。GBA のヘッダは中身を問わない mGBA 用の最小のもの
    .syntax unified
    .arm
    .section .text.start
    .global _start
_start:
    b reset
    .fill 188, 1, 0                 @ ヘッダ（ロゴ等は空。mGBA は読まずに動く）
reset:
    mov r0, #0x12                   @ IRQ モードのスタック
    msr cpsr_c, r0
    ldr sp, =0x03007FA0
    mov r0, #0x1F                   @ システムモード
    msr cpsr_c, r0
    ldr sp, =0x03007E00
    ldr r0, =irq_handler
    ldr r1, =0x03007FFC
    str r0, [r1]
    ldr r0, =main
    mov lr, pc
    bx r0
1:  b 1b

@ VBlank の割り込み: IF を消し、BIOS の割り込み記録（0x03007FF8）に立てる（VBlankIntrWait 用）
irq_handler:
    mov r0, #0x04000000
    add r0, r0, #0x200
    ldrh r1, [r0, #2]               @ IF
    strh r1, [r0, #2]
    ldr r2, =0x03007FF8
    ldrh r3, [r2]
    orr r3, r3, r1
    strh r3, [r2]
    bx lr
    .pool
