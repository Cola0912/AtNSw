@ hexpad — Claude が操作しやすい読み書きエディタ（Switch 版 FRLG 日本語版向け、自作）
@
@ 呼び方: 関数として bl / bx で呼ぶ（flag3 の簡易版エディタの SELECT と同じ呼ばれ方）。START で r0=0 を返して戻る。
@ 位置に依存しない（自分のリテラルは pc 相対）。置く場所は 4 バイト境界にすること。
@ 外部のアドレスはビルド時に --defsym で渡す（profiles/<版>/profile.json か、試験用 ROM のもの）:
@   AddWindow, FillWindowPixelBuffer, AddTextPrinterParameterized3, ReadKeys, RemoveWindow, CopyBgTilemapBufferToVram,
@   gMain, BG0_MAP
@ どれも flag3 の完成版エディタが実機で同じ呼び方で使っているもの（RESEARCH.md 2）。キーは gMain+0x30（newAndRepeatedKeys）だけを読む。
@
@ 画面（BG0 のマップ 30×20 マスに、窓に描いた 0〜F の字のタイルを並べる。flag3 と同じ方法）:
@   0 行目: [アドレス 8 けた] _ [入力 8 けた(赤)] _ [入力の個数 1 けた] _ [結果 2 けた]
@   1〜19 行目: [行アドレスの下 4 けた] [12 バイト = 24 けた] [12 バイトの和の下 8 ビット 2 けた(赤)]
@ 操作（押した瞬間で判定。同時押しは同じフレームで入る）:
@   → (+A=1 +B=2 +L=4 +R=8 の同時押し)  4 ビットを入力に足す（最大 8 けた）
@   ←  入力を消す
@   ↑  入力 8 けた: アドレスにする / 入力なし: 228 バイト戻る
@   ↓  入力 4 けた EEVV: いまのアドレスの値が EE のときだけ VV を書き、読み直して確かめ、アドレス +1
@      入力なし: 228 バイト進む
@   START  終わる
@ 結果: 00 なし / 0A 書いた / AD アドレスを変えた / EC 入力の個数が違う / EE 変更前の値が違う（書かない）
@       EF 書いた値が読み直しで違う / EA 書けない場所（RAM の 0x02/0x03 以外）

@ 置き方: 前半（.hp_a）を SB2+0xB20、後半（.hp_b）を SB2+0xE18 に置く（flag3 のエディタ SB2+0xC98..0xE17 をまたぐ）。
@ 2 つは同じだけずれるので、相対の分岐（b / bl）でつながる。リテラルは各部分の .ltorg に置く。
    .syntax unified
    .thumb
    .section .hp_a, "ax"
    .align 2
    .global hexpad
hexpad:
    push {r4-r7, lr}
    mov r0, r8
    push {r0}                     @ r8 は呼び出し元のために残す
    adr r0, tmpl
    ldr r3, =AddWindow
    bl callr3
    cmp r0, #0xFF
    bne 4f
    b ret0                        @ 窓が作れなければ何もせず戻る
4:
    lsls r6, r0, #16              @ r6: [23:16] 窓番号, [15:8] 結果, [7:0] 入力の個数
    lsrs r0, r6, #16
    movs r1, #0x11
    ldr r3, =FillWindowPixelBuffer
    bl callr3
    adr r0, colN
    movs r1, #4
    bl print
    adr r0, colR
    movs r1, #12
    bl print
    movs r4, #2
    lsls r4, r4, #24              @ r4: アドレス（はじめは 0x02000000）
    movs r5, #0                   @ r5: 入力
    bl clearscreen
    b draw

loop:
    svc 5                         @ VBlankIntrWait
    ldr r3, =ReadKeys
    bl callr3
    ldr r3, =gMain
    ldrh r0, [r3, #0x30]          @ newAndRepeatedKeys
    cmp r0, #0
    beq loop
    movs r2, #8                   @ START
    tst r0, r2
    beq 5f
    b exit
5:
    lsls r2, r2, #1               @ RIGHT
    tst r0, r2
    bne k_push
    lsls r2, r2, #1               @ LEFT
    tst r0, r2
    bne k_clear
    lsls r2, r2, #1               @ UP
    tst r0, r2
    bne k_up
    lsls r2, r2, #1               @ DOWN
    tst r0, r2
    bne k_down
    b loop

k_push:
    lsls r1, r0, #30              @ A,B → bit 0,1
    lsrs r1, r1, #30
    lsrs r2, r0, #9               @ L (bit 9) → bit 2
    lsls r2, r2, #31
    lsrs r2, r2, #29
    orrs r1, r2
    lsrs r2, r0, #8               @ R (bit 8) → bit 3
    lsls r2, r2, #31
    lsrs r2, r2, #28
    orrs r1, r2
    lsls r5, r5, #4
    orrs r5, r1
    lsls r2, r6, #24
    lsrs r2, r2, #24              @ 個数
    cmp r2, #8
    bhs 6f                        @ 8 けたを超えたら、古いけたが押し出されるだけ
    adds r6, #1
6:
    b draw

k_clear:
    movs r1, #0
    b setres_clear

k_up:
    lsls r2, r6, #24
    lsrs r2, r2, #24
    cmp r2, #0
    beq page_up
    cmp r2, #8
    bne bad_count
    movs r4, r5
    movs r1, #0xAD
    b setres_clear
page_up:
    subs r4, #228
    b draw

k_down:
    lsls r2, r6, #24
    lsrs r2, r2, #24
    cmp r2, #0
    beq page_down
    cmp r2, #4
    bne bad_count
    lsrs r0, r4, #24              @ 書けるのは 0x02xxxxxx と 0x03xxxxxx だけ
    subs r0, #2
    cmp r0, #1
    bhi bad_area
    lsrs r1, r5, #8
    lsls r1, r1, #24
    lsrs r1, r1, #24              @ EE
    ldrb r0, [r4]
    cmp r0, r1
    bne bad_old
    lsls r1, r5, #24
    lsrs r1, r1, #24              @ VV
    strb r1, [r4]
    ldrb r0, [r4]
    cmp r0, r1
    bne bad_verify
    adds r4, #1
    movs r1, #0x0A
    b setres_clear
page_down:
    adds r4, #228
    b draw
bad_count:
    movs r1, #0xEC
    b setres_clear
bad_area:
    movs r1, #0xEA
    b setres_clear
bad_old:
    movs r1, #0xEE
    b setres_clear
bad_verify:
    movs r1, #0xEF
setres_clear:                     @ r1 = 結果。入力を消す
    lsrs r6, r6, #16
    lsls r6, r6, #8
    orrs r6, r1
    lsls r6, r6, #8               @ 個数 0
    movs r5, #0
    b draw

@ print: 0〜F を窓に描く。r0 = 色の表, r1 = 上からの位置
print:
    push {lr}
    sub sp, #12
    str r0, [sp]
    movs r2, #0
    str r2, [sp, #4]
    adr r2, hexstr
    str r2, [sp, #8]
    movs r3, r1
    lsrs r0, r6, #16
    movs r1, #0
    movs r2, #0
    ldr r7, =AddTextPrinterParameterized3
    bl callr7
    add sp, #12
    pop {pc}

callr3:
    bx r3
callr7:
    bx r7


    .align 2
tmpl:   .byte 0, 2, 3, 0x11, 3, 0x0F, 0x8F, 0x00      @ 窓: bg0, x2, y3, 幅 17, 高さ 3, パレット 15, タイル 0x8F（flag3 と同じ）
colN:   .byte 0, 2, 3, 0
colR:   .byte 0, 5, 4, 0
hexstr: .byte 0xA1,0xA2,0xA3,0xA4,0xA5,0xA6,0xA7,0xA8,0xA9,0xAA,0xBB,0xBC,0xBD,0xBE,0xBF,0xC0,0xFF
    .align 2
    .ltorg

    .section .hp_b, "ax"
    .align 2
draw:
    ldr r7, =BG0_MAP
    @ 0 行目
    movs r0, r4
    movs r1, #8
    movs r2, r7
    ldr r3, =TILE_N
    bl hexout
    movs r0, r5
    movs r1, #8
    movs r2, r7
    adds r2, #18                 @ 9 列目
    ldr r3, =TILE_R
    bl hexout
    lsls r0, r6, #24
    lsrs r0, r0, #24
    movs r1, #1
    movs r2, r7
    adds r2, #36                 @ 18 列目
    ldr r3, =TILE_N
    bl hexout
    lsrs r0, r6, #8
    movs r1, #2
    movs r2, r7
    adds r2, #40                 @ 20 列目
    ldr r3, =TILE_N
    bl hexout
    @ 1〜19 行目
    movs r0, r4                   @ 行アドレス
    push {r4, r5}
    movs r4, r0
    movs r5, #19
row:
    adds r7, #0x40
    movs r0, r4
    movs r1, #4
    movs r2, r7
    ldr r3, =TILE_N
    bl hexout                     @ r2 は書いた後ろを指して戻る
    movs r0, #0
    mov r12, r0                   @ 和
    movs r0, #12
    mov r8, r0                    @ 残りのバイト数（r8 は呼ばれる側が保存しないので、ここだけで使う）
col:
    ldrb r0, [r4]
    add r12, r0
    adds r4, #1
    movs r1, #2
    ldr r3, =TILE_N
    bl hexout
    mov r0, r8
    subs r0, #1
    mov r8, r0
    bne col
    mov r0, r12
    movs r1, #2
    ldr r3, =TILE_R
    bl hexout
    subs r5, #1
    bne row
    pop {r4, r5}
    b loop

exit:
    lsrs r0, r6, #16
    ldr r3, =RemoveWindow
    bl callr3b
    movs r0, #0
    ldr r3, =CopyBgTilemapBufferToVram
    bl callr3b
ret0:
    pop {r0}
    mov r8, r0
    movs r0, #0
    pop {r4-r7, pc}

@ hexout: r0 の下位 r1 けたを、r2 の位置から 16 ビットずつ書く。r3 = 0 のタイル。r2 は書いた後ろを返す。r0, r1 を壊す
hexout:
    push {r4, r5}
    lsls r4, r1, #2
1:
    subs r4, #4
    movs r5, r0
    lsrs r5, r5, r4
    lsls r5, r5, #28
    lsrs r5, r5, #28
    adds r5, r3
    strh r5, [r2]
    adds r2, #2
    cmp r4, #0
    bgt 1b
    pop {r4, r5}
    bx lr

@ clearscreen: 30×20 マスを空白タイルにする
clearscreen:
    ldr r0, =BG0_MAP
    ldr r1, =TILE_BLANK
    movs r2, #20
2:
    movs r3, #30
3:
    strh r1, [r0]
    adds r0, #2
    subs r3, #1
    bne 3b
    adds r0, #4                   @ 32 マスの行の残り 2 マス
    subs r2, #1
    bne 2b
    bx lr

callr3b:
    bx r3
    .align 2
    .ltorg
hexpad_end:
