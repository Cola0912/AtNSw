@ ゲームの関数を本編の繰り返しの中で 1 回だけ呼ぶ踏み台（試験・入れる道具用）
@
@ 使い方: vars に 呼ぶ関数（Thumb なら +1）・引数 0〜3・元の callback1 を書き、
@ gMain.callback1 を stub+1 にする。次のフレームで関数を呼び、戻り値を result に書き、
@ callback1 を元に戻して done = 1 にする。
@ 置き場所は -Ttext で決める（試験では EWRAM の空き 0x0203A180）。

    .equ GMAIN, 0x030022E0

    .syntax unified
    .thumb
    .text
    .align 2
    .global stub
stub:
    push    {r4, lr}
    adr     r4, vars
    ldr     r0, [r4, #0]            @ 呼ぶ関数
    mov     r12, r0
    ldr     r0, [r4, #4]            @ 引数 0
    ldr     r1, [r4, #8]            @ 引数 1
    ldr     r2, [r4, #12]           @ 引数 2
    ldr     r3, [r4, #16]           @ 引数 3
    bl      call_r12
    str     r0, [r4, #20]           @ 戻り値
    ldr     r1, [r4, #24]           @ 元の callback1
    ldr     r2, =GMAIN
    str     r1, [r2]
    movs    r0, #1
    str     r0, [r4, #28]           @ 終わった印
    pop     {r4}
    pop     {r0}
    bx      r0
call_r12:
    bx      r12
    .align 2
    .pool
    .global vars
vars:
    .word 0, 0, 0, 0, 0, 0, 0, 0    @ 関数・引数 0〜3・戻り値・元の callback1・終わった印
