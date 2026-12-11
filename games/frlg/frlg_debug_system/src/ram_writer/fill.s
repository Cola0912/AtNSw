@ fill — 決まった並びで RAM を埋める（空き調べ・転送量の節約に使う）
@ 組み立て時に FILL_START・FILL_END・FILL_SEED を渡す。x = x * 1664525（32 ビット）で進む。
    .syntax unified
    .thumb
    .align 2
    .global fill
fill:
    push {r4, lr}
    ldr r0, =FILL_START
    ldr r1, =FILL_END
    ldr r2, =FILL_SEED
    ldr r3, =1664525
1:  str r2, [r0]
    adds r0, #4
    muls r2, r3, r2
    cmp r0, r1
    blo 1b
    movs r0, #0
    pop {r4, pc}
    .pool
