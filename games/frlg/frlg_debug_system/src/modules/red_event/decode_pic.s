@ 初代レッド戦: 初代の絵の展開（戦闘中の常駐 battle_hook.s から呼ぶ）
@
@ 置き場: SB2 の空き（バトルタワーの余白、ファミコンの台本のうしろ。module_builder.build_field が SB2 に置く物に足す）。
@ 常駐の置き場（gSaveDataBuffer の中、1648 バイト）に入らなくなったので外へ出した（2026-12-14）。
@ SB2 は戦闘に入るときに動くので、どこに置いても動くように組む（分岐は相対、番地は自分のうしろの literal だけ）。
@ 常駐は gSaveBlock2Ptr + DEC_OFF + 1 を呼ぶ。
    .equ GFX_PTR,      0x02023F78   @ gMonSpritesGfxPtr（+16 sprites[3]）
    .equ WORK_OFF,     0x1200       @ 作業場（sprites[3] の中。戦闘の曲は 0x1200 まで）

    .syntax unified
    .thumb
    .text
    .align 2
    .global decode
@ r0 = 絵（784 バイトの濃さ 2 ビット）、r1 = 写し先（64×64 の 4bpp、2048 バイト）、r2 = 縦の位置（56×56 を置く行）
@ 透明は、ふちから白を 4 方向に塗りつぶして届く所（pack_flash.flood と同じ手順。初代の絵の作り方と同じ決め方）。
@ 作業場は sprites[3] + WORK_OFF（58×58。まわり 1 ドットは 0 = 透明）。戦闘の曲はその手前まで
decode:
    push    {r4-r7, lr}
    mov     r4, r8
    mov     r5, r9
    push    {r4, r5}
    push    {r2}                        @ [sp] = 縦の位置
    mov     r8, r1                      @ r8 = 写し先
    mov     r9, r0                      @ r9 = 絵
    ldr     r0, =GFX_PTR
    ldr     r0, [r0]
    ldr     r7, [r0, #16]
    ldr     r0, =WORK_OFF
    adds    r7, r7, r0                  @ r7 = 作業場
    movs    r0, #0
    adds    r1, r7, #0
    ldr     r2, =841                    @ 3364 バイトを 0 に
60: stmia   r1!, {r0}
    subs    r2, #1
    bne     60b
    @ 濃さ＋1（1 = 白）を置く
    movs    r2, #0                      @ k
    movs    r4, #59
    adds    r4, r7, r4
    movs    r3, #0                      @ x
61: lsrs    r0, r2, #2
    mov     r1, r9
    ldrb    r0, [r1, r0]
    lsls    r1, r2, #30
    lsrs    r1, r1, #29                 @ (k & 3) * 2
    lsrs    r0, r0, r1
    movs    r1, #3
    ands    r0, r1
    subs    r6, r4, r7
    subs    r6, #58
    ldrb    r6, [r7, r6]                @ 上の行（1 行目の上はまわりの 0）
    subs    r6, #1
    ands    r6, r1                      @ 上の濃さ（0 なら 3）
    eors    r0, r6                      @ 絵は上の行との XOR で持っている
    adds    r0, #1
    strb    r0, [r4]
    adds    r4, #1
    adds    r2, #1
    adds    r3, #1
    cmp     r3, #56
    bne     62f
    movs    r3, #0
    adds    r4, #2
62: ldr     r0, =3136
    cmp     r2, r0
    blo     61b
    @ 塗りつぶし: 白で隣に 0 があれば 0 に。前から・後ろからを交互に、変わらなくなるまで
    movs    r6, #58
    movs    r5, #1                      @ 向き
63: movs    r3, #0                      @ 変わった印
    ldr     r2, =3246                   @ 59 〜 3304
    movs    r4, #59
    cmp     r5, #0
    bgt     64f
    ldr     r4, =3304
64: adds    r4, r7, r4
65: ldrb    r0, [r4]
    cmp     r0, #1
    bne     67f
    subs    r1, r4, #1
    ldrb    r0, [r1]
    cmp     r0, #0
    beq     66f
    ldrb    r0, [r4, #1]
    cmp     r0, #0
    beq     66f
    subs    r1, r4, r6
    ldrb    r0, [r1]
    cmp     r0, #0
    beq     66f
    ldrb    r0, [r4, r6]
    cmp     r0, #0
    bne     67f
66: movs    r0, #0
    strb    r0, [r4]
    movs    r3, #1
67: adds    r4, r4, r5
    subs    r2, #1
    bne     65b
    negs    r5, r5
    cmp     r3, #0
    bne     63b
    @ 4bpp へ（0 = 透明のまま）
    movs    r0, #0
    mov     r1, r8
    movs    r2, #128
    lsls    r2, r2, #2                  @ 512 語
68: stmia   r1!, {r0}
    subs    r2, #1
    bne     68b
    movs    r4, #59
    adds    r4, r7, r4                  @ 読む所
    movs    r5, #0                      @ y
    movs    r3, #0                      @ x
69: ldrb    r6, [r4]
    cmp     r6, #0
    beq     70f
    ldr     r1, [sp]
    adds    r1, r5, r1                  @ Y = y + 縦の位置
    lsrs    r2, r1, #3
    lsls    r2, r2, #8                  @ (Y >> 3) * 256
    lsls    r1, r1, #29
    lsrs    r1, r1, #27                 @ (Y & 7) * 4
    adds    r2, r2, r1
    adds    r1, r3, #4                  @ X
    lsrs    r0, r1, #3
    lsls    r0, r0, #5                  @ (X >> 3) * 32
    adds    r2, r2, r0
    lsls    r0, r1, #29
    lsrs    r0, r0, #30                 @ (X & 7) >> 1
    adds    r2, r2, r0
    lsls    r0, r1, #31
    lsrs    r0, r0, #29                 @ (X & 1) * 4
    lsls    r6, r6, r0
    add     r2, r8
    ldrb    r0, [r2]
    orrs    r0, r6
    strb    r0, [r2]
70: adds    r4, #1
    adds    r3, #1
    cmp     r3, #56
    bne     69b
    movs    r3, #0
    adds    r4, #2
    adds    r5, #1
    cmp     r5, #56
    bne     69b
    add     sp, #4
    pop     {r4, r5}
    mov     r8, r4
    mov     r9, r5
    pop     {r4-r7}
    pop     {r0}
    bx      r0

    .align 2
    .pool

