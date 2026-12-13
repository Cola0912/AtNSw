@ 初代レッド戦: 戦闘の間だけ動く常駐コード
@
@ 置き場: フラッシュの区画 30 の +0x40 に入れておき（tools/red_event/pack_flash.py）、話しかけたときに
@ red_battle.s が区画の頭 0x40＋このコードを HOOK_BASE（gSaveDataBuffer の中の、ROM から名指しされない所）へ
@ ReadFlash で読み、VBlank の口につなぐ。だからこのコードは HOOK_BASE + 0x40 で組む。
@ gSaveDataBuffer はフラッシュを読み書きするときだけ使われる。話しかけてから戦闘が終わるまでレポートは書けないので、
@ その間は消えない（docs/ewram_free.md の注意）。
@
@ hook_vblank（毎フレーム、割り込みの中）:
@   - gMain.callback1 が BattleMainCB1 なら battle_cb1 に差し替える（戦闘が始まった印 state = 1）
@   - state = 1 のあとフィールド（CB1_Overworld）に戻ったら、口を saved に戻して外れる
@   - 戦闘が始まらないまま 1200 フレーム（20 秒）たったら外れる
@   - 最後に saved（元の VBlank 処理、または B+SELECT の常駐）へそのまま飛ぶ
@
@ battle_cb1（戦闘中の gMain.callback1）: BattleMainCB1 を呼んだあと
@   0. 戦闘で最初に呼ばれたとき: 区画 30・31（8192 バイト）を sprites[3] に読み、LZ77 の絵を sprites[2] へ、
@      LZ77 の曲（初代の曲を m4a の GB 音源の曲にしたもの）を sprites[3] の頭へ展開して、番地を直して鳴らす
@      （シングル戦では sprites[2]・[3] は使われない）。負けたら、戦闘の後始末で置き場が消える前に曲を止める
@   1. title_fix: 戦闘の文章の「しゅじんこう」を「モノクロ」に置き換える（文章は callback1 で作られ、
@      callback2 の RunTextPrinters で描かれるので、元の肩書きは画面に出ない）
@   2. gfx_fix: 敵の絵（gMonSpritesGfxPtr->sprites[1] の 1 コマ目）を初代の絵に描き直す
@   3. box_fix: 敵の HP の枠・HP のバー・手持ちのボールの列を灰色（4 階調）にする
@      - 枠とバーのパレットは自分の物と共有なので、空きのパレットを 2 枚もらって灰色の写しを置き、
@        敵の枠・バーのスプライト（型で見分ける）の paletteNum をそこへ向ける
@      - ボールの列のパレットは敵だけの物なので、その場で灰色にする
@      - 戦闘で最初に呼ばれたとき、区画 30・31（8192 バイト）を sprites[3] に読む（シングル戦では使われない）
@      - 毎フレーム、sprites[1] の 1 コマ目の 32 ビット和（指紋）を取り、区画の表にあれば初代の絵に展開し直す
@      - そのあと、敵のスプライト（gBattlerSpriteIds[1]）が sprites[1] を使っていれば、VRAM のタイルと
@        パレット（OBJ。ポケモンなら BG 9 も）を書き換える
@
@ 番地（switch_jp_fr。docs/red_event_research.md）
    .equ GMAIN,        0x030022E0   @ gMain（+0 が callback1）
    .equ INTR_VBLANK,  0x03002740   @ gIntrTable の VBlank の口
    .equ BATTLE_CB1,   0x080153B9   @ BattleMainCB1
    .equ FIELD_CB1,    0x08059605   @ CB1_Overworld
    .equ DISP_STR,     0x020228F8   @ gDisplayedStringBattle
    .equ GFX_PTR,      0x02023F78   @ gMonSpritesGfxPtr（+8 sprites[1]、+16 sprites[3]、+0x94 images[1]）
    .equ SPRITES,      0x020205B8   @ gSprites（1 つ 0x44 バイト。+4 oam の 3 語目、+0x0C images）
    .equ SPRITE_IDS,   0x02023CA0   @ gBattlerSpriteIds
    .equ PLTT_UNFADED, 0x02037128   @ gPlttBufferUnfaded
    .equ PLTT_FADED,   0x02037528   @ gPlttBufferFaded
    .equ READ_FLASH,   0x081C6071   @ ReadFlash(区画, 位置, 写し先, 長さ)
    .equ OBJ_VRAM,     0x06010000
    .equ MAGIC,        0x02444552   @ 'RED' 版 2（絵と曲は LZ77）
    .equ MPLAY_BGM,    0x030073D0   @ gMPlayInfo_BGM（gMPlayTable[0].info。+0 songHeader）
    .equ MPLAY_START,  0x081C4E31   @ MPlayStart(info, 曲の見出し)（m4aSongNumStart 0x081C46CC の bl）
    .equ MPLAY_STOP,   0x081C4F15   @ m4aMPlayStop(info)（m4aMPlayAllStop 0x081C4800 の bl）
    .equ OUTCOME,      0x02023DE6   @ gBattleOutcome
    .equ PAL_FADE,     0x020379E8   @ gPaletteFade（+7 の 7 ビット目が active）
    .equ PAL_TAGS,     0x03000DE8   @ sSpritePaletteTags（u16 × 16。空きは 0xFFFF。IndexOfSpritePaletteTag 0x0800BEE0 の literal）
    .equ PAL_RESERVED, 0x03003084   @ sReservedSpritePaletteCount（u8。戦闘では 0〜3 番がポケモン用に予約され、表には書かれない）
    .equ T_HBOX_OPP,   0x08216624   @ sHealthboxOpponentSpriteTemplates[0]（敵の HP の枠。左右 2 つのスプライトが同じ型）
    .equ T_HBAR_OPP,   0x0821668C   @ sHealthbarSpriteTemplates[1]（敵の HP のバー）
    .equ TAG_HBOX_PAL, 55039        @ TAG_HEALTHBOX_PAL（自分の枠と共有）
    .equ TAG_HBAR_PAL, 55044        @ TAG_HEALTHBAR_PAL（自分のバーと共有）
    .equ TAG_SUM_BAR,  55057        @ TAG_PARTY_SUMMARY_BAR_OPPONENT_PAL（敵だけ）
    .equ TAG_SUM_BALL, 55059        @ TAG_PARTY_SUMMARY_BALL_OPPONENT_PAL（敵だけ）
    .equ TAG_GRAY_A,   0x5245       @ 自前: 灰色の枠
    .equ TAG_GRAY_B,   0x5246       @ 自前: 灰色のバー
    .equ STR_MAX,      300
    .equ GIVE_UP,      1200

    .syntax unified
    .thumb
    .text
    .align 2
    .global hook_vblank
hook_vblank:
    push    {r4, lr}
    ldr     r0, =GMAIN
    ldr     r1, [r0]                    @ callback1
    ldr     r2, =BATTLE_CB1
    cmp     r1, r2
    bne     1f
    ldr     r2, =battle_cb1 + 1
    str     r2, [r0]
    ldr     r2, =state
    movs    r3, #1
    str     r3, [r2]
    b       9f
1:  ldr     r2, =battle_cb1 + 1
    cmp     r1, r2
    beq     9f
    ldr     r2, =state
    ldr     r3, [r2]
    cmp     r3, #0
    beq     2f
    ldr     r2, =FIELD_CB1
    cmp     r1, r2
    bne     9f
    b       8f
2:  ldr     r2, =count
    ldr     r3, [r2]
    adds    r3, #1
    str     r3, [r2]
    ldr     r2, =GIVE_UP
    cmp     r3, r2
    blo     9f
8:  ldr     r0, =saved
    ldr     r0, [r0]
    ldr     r1, =INTR_VBLANK
    str     r0, [r1]
9:  ldr     r0, =saved
    ldr     r0, [r0]
    pop     {r4}
    pop     {r3}
    mov     lr, r3
    bx      r0

    .align 2
    .pool

    .align 2
battle_cb1:
    push    {r4-r7, lr}
    ldr     r0, =BATTLE_CB1
    bl      call_r0
    bl      title_fix
    bl      gfx_fix
    bl      box_fix
    bl      music_end
    pop     {r4-r7}
    pop     {r0}
    bx      r0

@ ---------------------------------------------------------------- 肩書き
title_fix:
    push    {r4-r7, lr}
    ldr     r4, =DISP_STR
    ldr     r6, =STR_MAX
10: ldrb    r0, [r4]
    cmp     r0, #0xFF
    beq     19f
    ldr     r5, =key_len
    ldrb    r1, [r5]
    adds    r5, #2
    movs    r2, #0
11: ldrb    r3, [r4, r2]
    ldrb    r7, [r5, r2]
    cmp     r3, r7
    bne     18f
    adds    r2, #1
    cmp     r2, r1
    blo     11b
    ldr     r5, =key_len
    ldrb    r2, [r5, #1]
    adds    r5, #2
    adds    r5, r5, r1
    movs    r3, #0
12: ldrb    r7, [r5, r3]
    strb    r7, [r4, r3]
    adds    r3, #1
    cmp     r3, r2
    blo     12b
    adds    r0, r4, r2
    adds    r3, r4, r1
13: ldrb    r7, [r3]
    strb    r7, [r0]
    adds    r3, #1
    adds    r0, #1
    cmp     r7, #0xFF
    bne     13b
    adds    r4, r4, r2
    b       10b
18: adds    r4, #1
    subs    r6, #1
    bne     10b
19: pop     {r4-r7}
    pop     {r0}
    bx      r0

@ ---------------------------------------------------------------- 絵
gfx_fix:
    push    {r4-r7, lr}
    ldr     r0, =GFX_PTR
    ldr     r4, [r0]                    @ r4 = gMonSpritesGfxPtr
    cmp     r4, #0
    bne     1f
    b       39f
1:  ldr     r6, [r4, #12]               @ r6 = sprites[2]（展開した絵の置き場）
    ldr     r0, =loaded
    ldr     r0, [r0]
    cmp     r0, #0
    bne     30f
    @ 初回: 区画 30・31 を sprites[3] に読む
    ldr     r7, [r4, #16]               @ r7 = sprites[3]
    movs    r5, #30
24: ldr     r0, =READ_FLASH
    mov     r12, r0
    adds    r2, r5, #0
    subs    r2, #30
    lsls    r2, r2, #12
    adds    r2, r7, r2                  @ 区画 30 → +0、31 → +4096
    adds    r0, r5, #0
    movs    r1, #0
    movs    r3, #1
    lsls    r3, r3, #12                 @ 4096
    bl      call_r12
    adds    r5, #1
    cmp     r5, #32
    blo     24b
    ldr     r0, [r7]
    ldr     r1, =MAGIC
    movs    r2, #2                      @ 2 = 中身が無い（何もしない）
    cmp     r0, r1
    bne     29f
    @ 絵（見出し＋表＋絵）→ sprites[2]
    ldrh    r0, [r7, #0x38]
    adds    r0, r7, r0
    adds    r1, r6, #0
    svc     #0x11                       @ LZ77UnCompWram
    @ 曲 → sprites[3] の頭（圧縮された曲は後ろにあるので、書く所が読む所を追い越さない）
    ldrh    r0, [r7, #0x3A]
    cmp     r0, #0
    beq     28f
    ldrh    r5, [r7, #0x3C]             @ 番地を直す表（展開したあとの位置）
    adds    r0, r7, r0
    adds    r1, r7, #0
    svc     #0x11
    adds    r5, r7, r5
    ldrh    r3, [r5]                    @ 数
27: cmp     r3, #0
    beq     26f
    adds    r5, #2
    ldrh    r0, [r5]
    adds    r0, r7, r0                  @ 直す所（4 バイト。4 の倍数とは限らない）
    movs    r1, #0
    movs    r2, #3
25: lsls    r1, r1, #8
    ldrb    r6, [r0, r2]
    orrs    r1, r6
    subs    r2, #1
    bpl     25b
    adds    r1, r1, r7
    strb    r1, [r0]
    lsrs    r1, r1, #8
    strb    r1, [r0, #1]
    lsrs    r1, r1, #8
    strb    r1, [r0, #2]
    lsrs    r1, r1, #8
    strb    r1, [r0, #3]
    subs    r3, #1
    b       27b
26: ldr     r0, =MPLAY_BGM
    adds    r1, r7, #0
    ldr     r2, =MPLAY_START
    mov     r12, r2
    bl      call_r12
    ldr     r0, =song
    str     r7, [r0]
28: movs    r2, #1
29: ldr     r0, =loaded
    str     r2, [r0]
    b       39f                         @ 描き直しは次のフレームから
30: cmp     r0, #1
    bne     39f
    @ 指紋（sprites[1] の 1 コマ目の 32 ビット和）
    ldr     r5, [r4, #8]                @ r5 = sprites[1]
    movs    r0, #0
    adds    r1, r5, #0
    movs    r2, #128
    lsls    r2, r2, #2                  @ 512
31: ldmia   r1!, {r3}
    adds    r0, r0, r3
    subs    r2, #1
    bne     31b
    @ 区画の表を引く
    ldrh    r1, [r6, #4]                @ 数
    ldrh    r2, [r6, #10]
    adds    r2, r6, r2                  @ 表
32: cmp     r1, #0
    beq     34f
    ldr     r3, [r2]
    cmp     r3, r0
    beq     33f
    adds    r2, #8
    subs    r1, #1
    b       32b
33: ldrb    r3, [r2, #6]                @ 種類
    ldr     r1, =pend_kind
    str     r3, [r1]
    movs    r3, #7
    ldrsb   r3, [r2, r3]                @ 縦の位置（足もとを FRLG の絵にそろえる）
    ldr     r1, =cur_yoff
    str     r3, [r1]
    ldrh    r0, [r2, #4]
    adds    r0, r6, r0                  @ 絵
    adds    r1, r5, #0
    bl      decode
    ldr     r1, =pending
    movs    r0, #1
    str     r0, [r1]
34: ldr     r0, =pending
    ldr     r0, [r0]
    cmp     r0, #0
    beq     39f
    @ 敵のスプライトが sprites[1] を使っているか
    ldr     r0, =SPRITE_IDS
    ldrb    r0, [r0, #1]
    movs    r1, #0x44
    muls    r0, r1, r0
    ldr     r1, =SPRITES
    adds    r7, r0, r1                  @ r7 = 敵のスプライト
    ldr     r0, [r7, #0x0C]
    adds    r1, r4, #0
    adds    r1, #0x94                   @ &images[1][0]
    cmp     r0, r1
    bne     39f
    @ VRAM のタイルへ写す（2048 バイト）
    ldrh    r0, [r7, #4]
    lsls    r0, r0, #22
    lsrs    r0, r0, #17                 @ tileNum * 32
    ldr     r1, =OBJ_VRAM
    adds    r1, r0, r1
    adds    r0, r5, #0
    movs    r2, #128
    lsls    r2, r2, #2                  @ 512 語
35: ldmia   r0!, {r3}
    stmia   r1!, {r3}
    subs    r2, #1
    bne     35b
    @ パレット: OBJ の paletteNum
    ldrh    r0, [r7, #4]
    lsrs    r0, r0, #12
    adds    r0, #16                     @ OBJ は 16 番目から
    bl      put_pal
    ldr     r0, =pend_kind
    ldr     r0, [r0]
    cmp     r0, #1
    bne     36f
    movs    r0, #9                      @ ポケモンは BG 8+battler にも同じ色を置く
    bl      put_pal
36: ldr     r1, =pending
    movs    r0, #0
    str     r0, [r1]
39: pop     {r4-r7}
    pop     {r0}
    bx      r0

    .align 2
    .pool

@ ---------------------------------------------------------------- 敵の枠を灰色に
box_fix:
    push    {r4-r7, lr}
    ldr     r0, =TAG_GRAY_A
    bl      get_slot
    adds    r6, r0, #0                  @ r6 = 灰色の枠の番号（無ければ 0xFF）
    ldr     r0, =TAG_GRAY_B
    bl      get_slot
    adds    r7, r0, #0                  @ r7 = 灰色のバーの番号
    @ 写し: 元の枠・バーの色を灰色にして、もらった番号へ
    ldr     r0, =TAG_HBOX_PAL
    bl      find_tag
    adds    r1, r6, #0
    bl      gray_pal
    ldr     r0, =TAG_HBAR_PAL
    bl      find_tag
    adds    r1, r7, #0
    bl      gray_pal
    @ 敵だけの物はその場で
    ldr     r0, =TAG_SUM_BAR
    bl      find_tag
    adds    r1, r0, #0
    bl      gray_pal
    ldr     r0, =TAG_SUM_BALL
    bl      find_tag
    adds    r1, r0, #0
    bl      gray_pal
    @ 敵の枠・バーのスプライトを灰色の番号へ向ける
    ldr     r4, =SPRITES
    movs    r5, #64
50: adds    r0, r4, #0
    adds    r0, #0x3E
    ldrb    r0, [r0]
    lsls    r0, r0, #31                 @ inUse
    beq     53f
    ldr     r0, [r4, #0x14]             @ template
    ldr     r1, =T_HBOX_OPP
    adds    r2, r6, #0
    cmp     r0, r1
    beq     51f
    ldr     r1, =T_HBAR_OPP
    adds    r2, r7, #0
    cmp     r0, r1
    bne     53f
51: cmp     r2, #16
    bhs     53f
    ldrh    r0, [r4, #4]
    lsls    r0, r0, #20
    lsrs    r0, r0, #20
    lsls    r2, r2, #12
    orrs    r0, r2
    strh    r0, [r4, #4]
53: adds    r4, #0x44
    subs    r5, #1
    bne     50b
    pop     {r4-r7}
    pop     {r0}
    bx      r0

@ r0 = 見出し → その見出しのパレットの番号（無ければ 0xFF）
find_tag:
    ldr     r1, =PAL_TAGS
    movs    r2, #0
54: ldrh    r3, [r1]
    cmp     r3, r0
    beq     55f
    adds    r1, #2
    adds    r2, #1
    cmp     r2, #16
    blo     54b
    movs    r2, #0xFF
55: adds    r0, r2, #0
    bx      lr

@ r0 = 自前の見出し → 番号。無ければ、予約の後ろ（AllocSpritePalette と同じ）から空き（0xFFFF）をもらって見出しを書く。
@ 空きも無ければ 0xFF
get_slot:
    push    {r4, lr}
    adds    r4, r0, #0
    bl      find_tag
    cmp     r0, #16
    blo     57f
    ldr     r1, =PAL_RESERVED
    ldrb    r2, [r1]
    ldr     r1, =PAL_TAGS
    ldr     r3, =0xFFFF
52: cmp     r2, #16
    bhs     56f
    lsls    r0, r2, #1
    ldrh    r0, [r1, r0]
    cmp     r0, r3
    beq     53f
    adds    r2, #1
    b       52b
53: lsls    r0, r2, #1
    strh    r4, [r1, r0]
    adds    r0, r2, #0
    b       57f
56: movs    r0, #0xFF
57: pop     {r4}
    pop     {r1}
    bx      r1

@ r0 = 元の番号、r1 = 写し先の番号（OBJ の 0〜15）。どちらかが無ければ何もしない。
@ unfaded は毎回、faded は暗転・明転の途中でないときだけ（途中はゲームが unfaded から作る）
gray_pal:
    push    {r4-r7, lr}
    cmp     r0, #16
    bhs     59f
    cmp     r1, #16
    bhs     59f
    lsls    r0, r0, #5
    lsls    r1, r1, #5
    ldr     r2, =PLTT_UNFADED + 0x200
    adds    r4, r2, r0                  @ r4 = 元
    adds    r5, r2, r1                  @ r5 = 写し先（unfaded）
    ldr     r2, =PAL_FADE
    ldrb    r2, [r2, #7]
    lsrs    r2, r2, #7
    mov     r12, r2                     @ 1 = 途中
    movs    r6, #16
58: ldrh    r2, [r4]
    movs    r7, #31
    adds    r3, r2, #0
    ands    r3, r7
    lsrs    r0, r2, #5
    ands    r0, r7
    adds    r3, r3, r0
    adds    r3, r3, r0
    lsrs    r0, r2, #10
    ands    r0, r7
    adds    r3, r3, r0              @ 赤 + 2 緑 + 青
    lsrs    r3, r3, #5              @ 段 0〜3
    movs    r0, #10
    muls    r0, r3, r0
    lsrs    r3, r3, #1
    adds    r0, r0, r3              @ 0・10・21・31
    lsls    r3, r0, #5
    orrs    r3, r0
    lsls    r0, r0, #10
    orrs    r3, r0
    strh    r3, [r5]
    mov     r0, r12
    cmp     r0, #0
    bne     56f
    ldr     r0, =PLTT_FADED - PLTT_UNFADED
    strh    r3, [r5, r0]
56: adds    r4, #2
    adds    r5, #2
    subs    r6, #1
    bne     58b
59: pop     {r4-r7}
    pop     {r0}
    bx      r0

@ 負けて戦闘が終わるとき、曲がまだ自前の物なら止める（置き場の sprites[3] は戦闘の後始末で消える）。
@ 勝ったときは勝利の曲に替わっているので何もしない
music_end:
    ldr     r3, =song
    ldr     r1, [r3]
    cmp     r1, #0
    beq     49f
    ldr     r0, =OUTCOME
    ldrb    r0, [r0]
    cmp     r0, #0
    beq     49f
    movs    r0, #0
    str     r0, [r3]
    ldr     r0, =MPLAY_BGM
    ldr     r2, [r0]
    cmp     r2, r1
    bne     49f
    ldr     r2, =MPLAY_STOP
    bx      r2                          @ m4aMPlayStop(r0) から battle_cb1 へ直接戻る
49: bx      lr

@ r0 = パレットの番号（0〜31）。区画の +0x10 の 16 色を、unfaded と faded の両方へ。r6 = 区画の中身
put_pal:
    push    {r4, lr}
    lsls    r0, r0, #5
    ldr     r1, =PLTT_UNFADED
    adds    r1, r1, r0
    ldr     r2, =PLTT_FADED
    adds    r2, r2, r0
    adds    r3, r6, #0
    adds    r3, #0x10
    movs    r4, #8
37: ldr     r0, [r3]
    str     r0, [r1]
    str     r0, [r2]
    adds    r3, #4
    adds    r1, #4
    adds    r2, #4
    subs    r4, #1
    bne     37b
    pop     {r4}
    pop     {r0}
    bx      r0

@ r0 = 絵（784 バイトの濃さ＋透明の連長）、r1 = 写し先（64×64 の 4bpp、2048 バイト）
@ pack_flash.decode_pic と同じ手順（縦の位置は cur_yoff）
decode:
    push    {r4-r7, lr}
    mov     r4, r8
    mov     r5, r9
    push    {r4, r5}
    mov     r8, r1                      @ r8 = 写し先
    movs    r2, #0
    movs    r3, #128
    lsls    r3, r3, #2                  @ 512 語を 0 に
40: stmia   r1!, {r2}
    subs    r3, #1
    bne     40b
    movs    r3, #196
    lsls    r3, r3, #2                  @ 784
    adds    r3, r0, r3
    mov     r9, r3                      @ r9 = 連長の読み位置
    movs    r1, #0                      @ t（最初の読み込みで 1 = 透明 になる）
    movs    r2, #0                      @ k
    movs    r3, #0                      @ 残りの長さ
    movs    r4, #0                      @ x
    movs    r5, #0                      @ y
41: cmp     r3, #0
    bne     42f
    mov     r6, r9
    ldrb    r3, [r6]
    adds    r6, #1
    mov     r9, r6
    movs    r6, #1
    eors    r1, r6
    b       41b
42: subs    r3, #1
    cmp     r1, #0
    bne     44f                         @ 透明
    lsrs    r6, r2, #2
    ldrb    r6, [r0, r6]
    lsls    r7, r2, #30
    lsrs    r7, r7, #29                 @ (k & 3) * 2
    lsrs    r6, r6, r7
    movs    r7, #3
    ands    r6, r7
    adds    r6, #1                      @ 色番号 1〜4
    ldr     r7, =cur_yoff
    ldr     r7, [r7]
    adds    r7, r5, r7                  @ Y = y + 縦の位置
    lsrs    r1, r7, #3
    lsls    r1, r1, #8                  @ (Y >> 3) * 256
    lsls    r7, r7, #29
    lsrs    r7, r7, #27                 @ (Y & 7) * 4
    adds    r1, r1, r7
    adds    r7, r4, #4                  @ X
    lsrs    r7, r7, #3
    lsls    r7, r7, #5                  @ (X >> 3) * 32
    adds    r1, r1, r7
    adds    r7, r4, #4
    lsls    r7, r7, #29
    lsrs    r7, r7, #30                 @ (X & 7) >> 1
    adds    r1, r1, r7
    adds    r7, r4, #4
    lsls    r7, r7, #31
    lsrs    r7, r7, #29                 @ (X & 1) * 4
    lsls    r6, r6, r7
    add     r1, r8
    ldrb    r7, [r1]
    orrs    r7, r6
    strb    r7, [r1]
    movs    r1, #0                      @ t は 0 のまま
44: adds    r2, #1
    adds    r4, #1
    cmp     r4, #56
    bne     45f
    movs    r4, #0
    adds    r5, #1
45: ldr     r6, =3136
    cmp     r2, r6
    blo     41b
    pop     {r4, r5}
    mov     r8, r4
    mov     r9, r5
    pop     {r4-r7}
    pop     {r0}
    bx      r0

call_r0:
    bx      r0
call_r12:
    bx      r12

    .align 2
    .pool
    .align 2
    .global saved
saved:     .word 0
state:     .word 0
count:     .word 0
loaded:    .word 0
pending:   .word 0
pend_kind: .word 0
cur_yoff:  .word 8
song:      .word 0                      @ 鳴らしている曲の見出し（sprites[3]）。0 = 鳴らしていない
@ 組み立ての道具が書き込む表: 長さ 2 バイト（KEY・REPL）＋ KEY ＋ REPL
    .global key_len
key_len:
    .byte 0, 0
    .space 30
