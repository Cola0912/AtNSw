@ band — フィールドの画面の一番上の行に、状態を白黒のマスで出す帯（Switch 版 FRLG 日本語版向け、自作）
@
@ VBlank の割り込み表（gIntrTable[4]）に入れて使う。先に NEXT（常駐コード、または元の VBlank）を
@ 呼んでから、自分の帯を描く。常駐コードには手を入れない（鎖でつなぐ形）。
@
@ 安全のため、フィールドのとき（gMain.callback1 == FIELD_CB1）かつ BG0 の設定が思った通りの
@ ときだけ描く。戦闘やメニューでは BG0 のタイルの置き場所が変わるので、何もしない。
@
@ 見た目: 8 マス（64×8 ドット）。1 マス = 4×4 ブロック、1 ブロック = 2×2 ドットで 1 ビット。
@   白（パレット 15 の色 1）= 1、暗い色（色 2）= 0。左が下位ビット、上の行が下位ニブル。
@ 中身（16 バイト）: [0,1] 目印 D5 3B / [2,3] フレーム数 / [4..7] gRngValue /
@   [8,9] X / [10,11] Y / [12] mapGroup / [13] mapNum / [14,15] 0〜13 の和
@
@ 外から渡す値（--defsym）: NEXT, GMAIN, FIELD_CB1, RNG_ADDR, SB1PTR, MAPBASE, CHARBASE, TILE0,
@   BG0CNT_OK, STATE_ADDR（常駐コードの state。0 なら判定しない）

    .thumb
    .syntax unified
    .section .text
    .global band
    .equ PALBANK, 15
    .equ NTILES, 8

band:
    push {r4-r7, lr}
    ldr r3, =nextptr
    ldr r3, [r3]
    bl callr3                     @ 先に本来の処理（外すときはここを読んで元に戻す）
    ldr r0, =GMAIN
    ldr r0, [r0]
    ldr r1, =FIELD_CB1
    cmp r0, r1
    bne 9f                        @ フィールド以外では描かない
    ldr r0, =0x04000008           @ BG0CNT
    ldrh r0, [r0]
    ldr r1, =BG0CNT_OK
    cmp r0, r1
    bne 9f                        @ BG0 の置き場所が違えば描かない
    ldr r0, =STATE_ADDR           @ 常駐コードの state（v2 が開いている間は 1）
    cmp r0, #0
    beq 1f                        @ 0 を渡されたら判定しない
    ldr r0, [r0]
    cmp r0, #0
    bne 9f                        @ v2 が開いている間は描かない（画面を取り合うため）
1:
    bl collect
    bl draw
9:  pop {r4-r7}
    pop {r3}
    bx r3

callr3:
    bx r3

@ ---- 16 バイト集める ----
collect:
    push {lr}
    ldr r0, =buf
    ldr r1, =0x3BD5               @ 目印（下位から D5 3B）
    strh r1, [r0, #0]
    ldr r2, =fcount
    ldrh r1, [r2]
    adds r1, #1
    strh r1, [r2]
    strh r1, [r0, #2]             @ フレーム数
    ldr r2, =RNG_ADDR
    ldr r1, [r2]
    str r1, [r0, #4]              @ gRngValue
    ldr r2, =SB1PTR
    ldr r2, [r2]
    ldrh r1, [r2, #0]
    strh r1, [r0, #8]             @ X
    ldrh r1, [r2, #2]
    strh r1, [r0, #10]            @ Y
    ldrh r1, [r2, #4]
    strh r1, [r0, #12]            @ mapGroup, mapNum
    movs r2, #0
    movs r3, #0
1:  ldrb r1, [r0, r3]
    adds r2, r2, r1
    adds r3, #1
    cmp r3, #14
    bne 1b
    strh r2, [r0, #14]            @ 和
    pop {pc}

@ ---- 絵とタイルマップを書く ----
draw:
    push {r4-r7, lr}
    ldr r4, =buf
    ldr r5, =CHARBASE             @ タイルの絵
    ldr r6, =nibtab
    movs r7, #0                   @ マス
2:  lsls r0, r7, #1
    ldrb r1, [r4, r0]
    adds r0, #1
    ldrb r2, [r4, r0]
    lsls r2, r2, #8
    orrs r1, r2                   @ r1 = このマスの 16 ビット
    movs r3, #0                   @ ブロック行
3:  lsls r0, r3, #2
    movs r2, r1
    lsrs r2, r0
    movs r0, #0x0F
    ands r2, r0
    lsls r2, r2, #2
    ldr r2, [r6, r2]              @ ニブル → 4 ドットぶんの語
    stmia r5!, {r2}
    stmia r5!, {r2}               @ 同じドット行を 2 回（2 ドットの高さ）
    adds r3, #1
    cmp r3, #4
    bne 3b
    adds r7, #1
    cmp r7, #NTILES
    bne 2b
    ldr r5, =MAPBASE              @ タイルマップ
    ldr r0, =TILE0 + (PALBANK << 12)
    movs r7, #NTILES
4:  strh r0, [r5]
    adds r5, #2
    adds r0, #1
    subs r7, #1
    bne 4b
    pop {r4-r7, pc}

    .align 2
nibtab:
    .word 0x22222222, 0x22222211, 0x22221122, 0x22221111
    .word 0x22112222, 0x22112211, 0x22111122, 0x22111111
    .word 0x11222222, 0x11222211, 0x11221122, 0x11221111
    .word 0x11112222, 0x11112211, 0x11111122, 0x11111111
    .global nextptr
nextptr:
    .word NEXT
fcount:
    .word 0
buf:
    .word 0, 0, 0, 0
