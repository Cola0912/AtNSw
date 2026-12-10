@ romdump — メモリ（ROM を含む）を画面に詰めて出し、自動でページをめくる（Switch 版 FRLG 日本語版向け、自作）
@
@ hexpad v2 のコマンド 08（呼ぶ）から呼ぶ: r0 = 始めのアドレス, r1 = ページ数, r2 = 1 ページのフレーム数。
@ 戻り値 r0 = 次に読むアドレス。始めに START が離されるのを待ち、その後で START を押すと途中で止まる。v2 が開いている間に呼ぶこと
@ （色の表 14 は v2 が 16 色にしている。終わったら v2 がそのまま画面を描き直す）。
@
@ 画面: 1 マス（8×8）= 1 バイト。左半分 = 上の 4 ビット、右半分 = 下の 4 ビット（色は v2 と同じ 16 色、0 は白）。
@   0 行目: [アドレス 4 バイト（上から）] [ページ番号の下 8 ビット] [前の 5 バイトの和] 残りは白
@   1〜19 行目: [29 バイト] [29 バイトの和]  → 1 ページ 551 バイト
@ 0 を白にするため、開いている間は BG0 だけを表示し（DISPCNT）、背景色（色の表 0 の 0 番）を白にする。終わると戻す。
@ タイル 0x8F+b（b = 0〜255）を使う（実機で 0xC2〜0x197 は 0 だった。終わった後は模様が残るが、どこからも指されない）。
@ 外部: ReadKeys, gMain, BG0_MAP, CHAR_C（タイル 0x8F の VRAM）, PLTT_U, PLTT_F

    .syntax unified
    .thumb
    .text
    .align 2
    .global romdump
romdump:
    push {r4-r7, lr}
    sub sp, #32
    str r0, [sp, #0]              @ アドレス
    str r1, [sp, #4]              @ 残りのページ
    str r2, [sp, #8]              @ 1 ページのフレーム数
    @ [12] DISPCNT, [16][20][28] 背景色（PLTT_U, PLTT_F, 画面）, [24] ページ番号
    movs r0, #0
    str r0, [sp, #24]             @ ページ番号
    ldr r3, =0x04000000           @ DISPCNT を取っておいて BG0 だけにする
    ldrh r0, [r3]
    str r0, [sp, #12]
    ldr r0, =0x0140
    strh r0, [r3]
    ldr r3, =PLTT_F               @ 背景色を取っておく（3 か所とも同じ値に戻す）
    ldrh r0, [r3]
    str r0, [sp, #16]
    ldr r0, =0x7FFF
    bl setbd
    ldr r1, =0xE08F               @ 画面を白（バイト 0 のマス）で埋める
    bl fillmap

    @ タイル 0x8F+b: 各行 = 上の 4 ビット ×4 ドット、下の 4 ビット ×4 ドット
    ldr r0, =CHAR_C
    movs r1, #0
    ldr r3, =0x1111
1:  lsrs r2, r1, #4
    muls r2, r3
    lsls r4, r1, #28
    lsrs r4, r4, #28
    muls r4, r3
    lsls r4, r4, #16
    orrs r2, r4
    movs r5, #8
2:  stmia r0!, {r2}
    subs r5, #1
    bne 2b
    adds r1, #1
    cmp r1, #255
    bls 1b
0:  bl frame                      @ 呼んだときの START が離されるまで待つ
    bne 0b

page:
    ldr r0, [sp, #4]
    cmp r0, #0
    beq done
    subs r0, #1
    str r0, [sp, #4]
    bl frame                      @ 描き換えは VBlank の直後に（途中の絵を撮られないように）
    bne done
    ldr r7, =BG0_MAP
    ldr r6, =0xE08F
    @ 0 行目
    ldr r5, [sp, #0]
    movs r4, #0                   @ 和
    movs r1, #24
3:  movs r0, r5
    lsrs r0, r1
    lsls r0, r0, #24
    lsrs r0, r0, #24
    adds r4, r0
    adds r0, r6
    strh r0, [r7]
    adds r7, #2
    subs r1, #8
    bpl 3b
    ldr r0, [sp, #24]
    lsls r0, r0, #24
    lsrs r0, r0, #24
    adds r4, r0
    adds r0, r6
    strh r0, [r7]
    lsls r0, r4, #24
    lsrs r0, r0, #24
    adds r0, r6
    strh r0, [r7, #2]
    @ 1〜19 行目
    ldr r7, =BG0_MAP + 0x40
    movs r3, #19
4:  movs r4, #0
    movs r2, #29
5:  ldrb r0, [r5]
    adds r5, #1
    adds r4, r0
    adds r0, r6
    strh r0, [r7]
    adds r7, #2
    subs r2, #1
    bne 5b
    lsls r0, r4, #24
    lsrs r0, r0, #24
    adds r0, r6
    strh r0, [r7]
    adds r7, #6                   @ 30 列目の後ろ + 見えない 2 列
    subs r3, #1
    bne 4b
    str r5, [sp, #0]
    ldr r0, [sp, #24]
    adds r0, #1
    str r0, [sp, #24]
    ldr r4, [sp, #8]              @ 残りのフレームを待つ
6:  subs r4, #1
    ble page
    bl frame
    bne done
    b 6b

done:
    ldr r3, =0x04000000
    ldr r0, [sp, #12]
    strh r0, [r3]
    ldr r0, [sp, #16]
    bl setbd
    ldr r1, =0xF08F               @ 画面を白に（v2 が描かない所が残らないように）
    bl fillmap
    ldr r0, [sp, #0]
    add sp, #32
    pop {r4-r7, pc}

@ fillmap: BG0 の 32×20 マスを r1 で埋める。r0, r2 を壊す
fillmap:
    ldr r0, =BG0_MAP
    ldr r2, =20 * 32
8:  strh r1, [r0]
    adds r0, #2
    subs r2, #1
    bne 8b
    bx lr

@ setbd: 背景色を r0 にする（PLTT_U, PLTT_F, 画面の 3 か所）
setbd:
    ldr r3, =PLTT_U
    strh r0, [r3]
    ldr r3, =PLTT_F
    strh r0, [r3]
    ldr r3, =0x05000000
    strh r0, [r3]
    bx lr

@ frame: 1 フレーム待ってキーを読む。START が押されていれば Z=0（bne で止まる）。r0-r3 を壊す
frame:
    push {lr}
    svc 5
    ldr r3, =ReadKeys
    bl callr3
    ldr r3, =gMain
    ldrh r0, [r3, #0x2C]
    movs r1, #8
    tst r0, r1
    pop {pc}

callr3:
    bx r3
    .align 2
    .ltorg
