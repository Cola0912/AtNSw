@ 初代レッド戦: 自宅 2 階のファミコンの前にレッドを出し、姿を初代（16×16・4 階調）にする
@
@ 置き場: SaveBlock1 の空き（ふしぎなおくりもの SB1+0x3120〜、824 バイト。docs/red_event_spec.md §3.6）。
@ レポートで残る。SaveBlock1 は場所が動くので、このコードは自分の番地を pc から求める（位置に依存しない）。
@ 毎フレームの VBlank で、IWRAM の小さな入口（field_launch.s）が gSaveBlock1Ptr + 0x3120 の目印を確かめて
@ field_tick を呼ぶ（r0 = この塊の頭）。
@
@ field_tick（割り込みの中。ゲームの関数は呼ばない）:
@   1. フィールド（gMain.callback1 == CB1_Overworld）で、いまのマップが設定のマップのときだけ動く
@   2. レッド（設定の NPC 番号）がまだいなければ、gMain.callback1 を spawn_cb に 1 フレームだけ差し替える
@      （本編の繰り返しの中で SpawnSpecialObjectEventParameterized を呼ぶため）
@   3. いれば、そのスプライトの images を自前の表（どのコマも 1 枚の置き場を指す）に向け、
@      向きに合った初代のコマを置き場に描き、VRAM とパレットにも書く
@
@ spawn_cb（本編の繰り返し。gMain.callback1 として 1 回だけ呼ばれる）:
@   CB1_Overworld を呼び、レッドを出して、gMain.callback1 を CB1_Overworld に戻す

    .equ GMAIN,        0x030022E0
    .equ SB1PTR,       0x03004238
    .equ FIELD_CB1,    0x08059605   @ CB1_Overworld
    .equ SPAWN,        0x080618F1   @ SpawnSpecialObjectEventParameterized(gfx, 動き, 番号, x+7, y+7, 高さ)
    .equ OBJ_EVENTS,   0x02036D68   @ gObjectEvents（1 つ 0x24 × 16）
    .equ SPRITES,      0x020205B8   @ gSprites（1 つ 0x44）
    .equ PLTT_UNFADED, 0x02037128
    .equ PLTT_FADED,   0x02037528
    .equ PAL_FADE,     0x020379E8   @ gPaletteFade（+7 の 7 ビット目が active）
    .equ OBJ_VRAM,     0x06010000

    .syntax unified
    .thumb
    .text
    .align 2
    .global field_head
field_head:
    .ascii "RF"                         @ 目印 'RF' 版 1（入口が確かめる）
    .byte 1, 0
    .global field_tick
field_tick:                             @ r0 = 塊の頭（field_head）
    push    {r4-r7, lr}
    mov     r4, r8
    mov     r5, r9
    push    {r4, r5}
    adr     r7, cfg                     @ r7 = 設定
    ldr     r1, =GMAIN
    ldr     r2, [r1]
    ldr     r3, =FIELD_CB1
    cmp     r2, r3
    bne     97f
    ldr     r1, =SB1PTR
    ldr     r1, [r1]
    ldrb    r2, [r1, #4]                @ mapGroup
    ldrb    r3, [r7, #0]
    cmp     r2, r3
    bne     97f
    ldrb    r2, [r1, #5]                @ mapNum
    ldrb    r3, [r7, #1]
    cmp     r2, r3
    beq     9f
97: b       99f
9:
    @ レッドを探す（active・番号・マップが合うもの）。ついでに主人公の座標も見る
    ldr     r4, =OBJ_EVENTS
    movs    r5, #16
    movs    r6, #0                      @ 見つかったレッド
10: ldrb    r0, [r4]
    lsls    r0, r0, #31
    beq     12f
    ldrb    r0, [r4, #8]
    ldrb    r2, [r7, #2]
    cmp     r0, r2
    bne     12f
    ldrb    r0, [r4, #9]
    ldrb    r2, [r7, #1]
    cmp     r0, r2
    bne     12f
    ldrb    r0, [r4, #10]
    ldrb    r2, [r7, #0]
    cmp     r0, r2
    bne     12f
    adds    r6, r4, #0
    b       13f
12: adds    r4, #0x24
    subs    r5, #1
    bne     10b
13: cmp     r6, #0
    bne     20f
    @ いない → 主人公がレッドの場所に立っていなければ、出してもらう
    ldr     r4, =OBJ_EVENTS
    movs    r5, #16
14: ldrb    r0, [r4]
    lsls    r0, r0, #31
    beq     15f
    ldrb    r0, [r4, #8]
    cmp     r0, #0xFF                   @ LOCALID_PLAYER
    bne     15f
    ldrh    r0, [r4, #0x10]
    ldrb    r2, [r7, #4]
    adds    r2, #7
    cmp     r0, r2
    bne     16f
    ldrh    r0, [r4, #0x12]
    ldrb    r2, [r7, #5]
    adds    r2, #7
    cmp     r0, r2
    beq     99f                         @ 重なるので待つ
    b       16f
15: adds    r4, #0x24
    subs    r5, #1
    bne     14b
16: adr     r0, spawn_cb
    adds    r0, #1
    ldr     r1, =GMAIN
    str     r0, [r1]
    b       99f

    @ いる → 姿を初代にする
20: ldrb    r0, [r6, #4]                @ spriteId
    movs    r1, #0x44
    muls    r0, r1, r0
    ldr     r1, =SPRITES
    adds    r5, r0, r1                  @ r5 = スプライト
    ldr     r1, =SB1PTR
    ldr     r1, [r1]
    ldrh    r2, [r7, #8]
    adds    r4, r1, r2                  @ r4 = 置き場（SB1 + BUF_OFF）: 表 10×8 ＋ 絵 256
    adds    r2, r4, #0
    adds    r2, #80                     @ r2 = 絵
    movs    r3, #10                     @ 表: どのコマも {絵, 0x100}
    adds    r0, r4, #0
    movs    r1, #1
    lsls    r1, r1, #8
21: str     r2, [r0]
    str     r1, [r0, #4]
    adds    r0, #8
    subs    r3, #1
    bne     21b
    str     r4, [r5, #0x0C]             @ sprite->images = 表
    @ 向き → コマ（下 0・上 1・左 2、右は左を裏返したもの）
    ldrb    r0, [r6, #0x18]
    movs    r1, #0x0F
    ands    r0, r1
    movs    r1, #0                      @ 南
    cmp     r0, #2
    bne     22f
    movs    r1, #1                      @ 北
22: cmp     r0, #3
    blo     23f
    movs    r1, #2                      @ 西・東
23: lsls    r1, r1, #6                  @ × 64 バイト
    adr     r0, frames
    adds    r0, r0, r1                  @ r0 = 初代のコマ（2bpp 4 タイル）
    adds    r1, r2, #0                  @ r1 = 絵（4bpp 8 タイル、16×32）
    bl      expand
    @ VRAM へ（oam の tileNum）
    ldrh    r0, [r5, #4]
    lsls    r0, r0, #22
    lsrs    r0, r0, #17                 @ tileNum * 32
    ldr     r1, =OBJ_VRAM
    adds    r1, r0, r1
    adds    r0, r4, #0
    adds    r0, #80
    movs    r3, #64                     @ 256 バイト = 64 語
24: ldmia   r0!, {r2}
    stmia   r1!, {r2}
    subs    r3, #1
    bne     24b
    @ パレット（OBJ の paletteNum。1 白・2 明るい灰・3 黒）
    ldrh    r0, [r5, #4]
    lsrs    r0, r0, #12
    lsls    r0, r0, #5
    movs    r1, #1
    lsls    r1, r1, #9                  @ OBJ は 0x200 から
    adds    r0, r0, r1
    ldr     r1, =PLTT_UNFADED
    adds    r1, r1, r0
    ldr     r2, =PLTT_FADED
    adds    r2, r2, r0
    mov     r8, r2
    ldr     r3, =PAL_FADE
    ldrb    r3, [r3, #7]
    lsrs    r3, r3, #7                  @ 1 = 暗転・明転の途中（faded はゲームが作るので触らない）
    mov     r9, r3
    adr     r0, colors
    movs    r3, #1
25: lsls    r2, r3, #1
    ldrh    r6, [r0, r2]
    strh    r6, [r1, r2]
    mov     r6, r9
    cmp     r6, #0
    bne     26f
    ldrh    r6, [r0, r2]
    add     r2, r8
    strh    r6, [r2]
26: adds    r3, #1
    cmp     r3, #4
    blo     25b
99: pop     {r4, r5}
    mov     r8, r4
    mov     r9, r5
    pop     {r4-r7}
    pop     {r0}
    bx      r0

@ r0 = 2bpp 4 タイル（左上・右上・左下・右下）、r1 = 4bpp 8 タイル（2 タイル幅）。上の 4 タイルは透明、下の 4 タイルに描く
@ 2bpp の色 0 は透明（初代のスプライトと同じ）、1〜3 はそのまま 1〜3 番の色
expand:
    push    {r4-r7, lr}
    movs    r2, #0
    movs    r3, #32                     @ 上 4 タイル = 128 バイト = 32 語
30: stmia   r1!, {r2}
    subs    r3, #1
    bne     30b
    movs    r7, #32                     @ 4 タイル × 8 行
31: ldrb    r2, [r0]                    @ r2 = lo | hi << 8
    ldrb    r3, [r0, #1]
    lsls    r3, r3, #8
    orrs    r2, r3
    adds    r0, #2
    movs    r6, #7                      @ s = 7 - x（左のドットから）
32: adds    r4, r2, #0                  @ 左のドット c(s) → 下の 4 ビット
    lsrs    r4, r6
    lsls    r4, r4, #31
    lsrs    r4, r4, #31
    adds    r6, #8
    adds    r5, r2, #0
    lsrs    r5, r6
    subs    r6, #9                      @ s - 1
    lsls    r5, r5, #31
    lsrs    r5, r5, #30
    orrs    r4, r5
    adds    r3, r2, #0
    lsrs    r3, r6                  @ 右のドット c(s-1) → 上の 4 ビット
    lsls    r3, r3, #31
    lsrs    r3, r3, #31
    adds    r6, #8
    adds    r5, r2, #0
    lsrs    r5, r6
    subs    r6, #9                      @ s - 2
    lsls    r5, r5, #31
    lsrs    r5, r5, #30
    orrs    r3, r5
    lsls    r3, r3, #4
    orrs    r4, r3
    strb    r4, [r1]
    adds    r1, #1
    cmp     r6, #0
    bge     32b
    subs    r7, #1
    bne     31b
    pop     {r4-r7}
    pop     {r0}
    bx      r0

    .align 2
spawn_cb:                               @ gMain.callback1 として本編から呼ばれる
    push    {r4, lr}
    ldr     r0, =FIELD_CB1
    bl      call_r0
    adr     r4, cfg
    ldr     r0, =SPAWN
    mov     r12, r0
    ldrb    r0, [r4, #5]                @ y
    adds    r0, #7
    movs    r1, #3                      @ 高さ
    push    {r0, r1}                    @ [sp] = y+7、[sp+4] = 高さ
    ldrb    r0, [r4, #6]                @ gfx
    ldrb    r1, [r4, #7]                @ 動き
    ldrb    r2, [r4, #2]                @ 番号
    ldrb    r3, [r4, #4]                @ x
    adds    r3, #7
    bl      call_r12
    add     sp, #8
    ldr     r0, =GMAIN
    ldr     r1, =FIELD_CB1
    str     r1, [r0]
    pop     {r4}
    pop     {r0}
    bx      r0

call_r0:
    bx      r0
call_r12:
    bx      r12

    .align 2
    .pool
@ 設定（組み立ての道具が書き換える）
    .align 2
cfg:
    .byte 4, 1                          @ +0 マップ組・番号（自宅 2 階）
    .byte 0x30, 0                       @ +2 レッドの NPC 番号・予備
    .byte 6, 6                          @ +4 x, y（ファミコンの前）
    .byte 18, 7                         @ +6 gfx（YOUNGSTER: 自分のパレットを持つ 16×32 の人）・動き（上を向く）
    .hword 0x348C                       @ +8 置き場（表＋絵 336 バイト）の SB1 からの位置
    .hword 0                            @ +10 予備
colors:
    .hword 0, 0x7FFF, 0x5294, 0x0000    @ 0 透明・1 白・2 明るい灰・3 黒（組み立ての道具が書き換える）
    .global frames
frames:
    .space 192                          @ 初代のコマ 下・上・左（2bpp 4 タイルずつ）
    .global field_end
field_end:
