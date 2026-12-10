@ dense — メモリを 1 画面 4476 バイトに詰めて出し、自動でページをめくる（Switch 版 FRLG 日本語版向け、自作。romdump の詰めた版）
@
@ hexpad v2 のコマンド 08（呼ぶ）から呼ぶ: r0 = 始めのアドレス, r1 = ページ数, r2 = 1 ページのフレーム数。
@ 戻り値 r0 = 次に読むアドレス。始めに START が離されるのを待ち、その後で START を押すと途中で止まる。
@
@ 画面: 0〜18 行目 × 30 マス = 570 マスに、空いているタイル 0x38〜0x197（352 枚）と 0x21D〜0x2F6（218 枚）を 1 枚ずつ割り当てる
@   （実機で 0 だった。0x200〜0x21C と 0x300〜 は使われている）。19 行目は v2 の画面のまま（読まない）。
@   1 マス = 4×4 区画（1 区画 = 2×2 ドット）、1 区画 = 4 ビット（色は v2 と同じ 16 色、0 は白）。
@   マスの中は上から 2 バイトずつ: [上の 4 ビット, 下の 4 ビット, 次の上, 次の下]。
@   1 行 = 240 バイト（マス c = 8c〜8c+7 バイト）。最後の 4 バイト = 確かめる値 s1, s2（それぞれ 16 ビット、下から）:
@     s1 = ページの先頭アドレスの上 16 ビット + 236 バイトの和、s2 = ページの先頭アドレス + 1 バイトごとの s1 の和
@     （読む側は、行から逆算したページの先頭アドレス 32 ビットが 0 行目の見出しと合う行だけを使う）。
@   0 行目の始め 8 バイト = [アドレス 4][アドレスの反転 4]（下から）。1 ページの中身 = 19×236−8 = 4476 バイト。
@ 開いている間は BG0 だけを表示し、背景色を白にする。終わると戻し、使ったタイルを 0 に戻す。
@ 外部: ReadKeys, gMain, BG0_MAP, CHAR_BASE（BG0 のタイルの VRAM = 0x06008000）, PLTT_U, PLTT_F

    .syntax unified
    .thumb
    .text
    .align 2
    .global dense
    .equ BUF, 0                   @ [sp+0..239] 1 行分
    .equ ADDR, 240
    .equ LEFT, 244
    .equ FPP, 248
    .equ DISP, 252
    .equ BD, 256
    .equ FRAME_SZ, 264
dense:
    push {r4-r7, lr}
    sub sp, #FRAME_SZ
    str r0, [sp, #ADDR]
    str r1, [sp, #LEFT]
    str r2, [sp, #FPP]
    ldr r3, =0x04000000
    ldrh r0, [r3]
    str r0, [sp, #DISP]
    movs r0, #0x14
    lsls r0, r0, #4                   @ 0x0140: BG0 だけ
    strh r0, [r3]
    ldr r3, =PLTT_F
    ldrh r0, [r3]
    str r0, [sp, #BD]
    ldr r0, =0x7FFF
    bl setbd
    @ 0〜18 行目にタイル 0x38〜0x197 → 0x21D〜0x2F6 を並べる（色の表 14）
    ldr r0, =BG0_MAP
    ldr r1, =0xE038
    ldr r4, =0xE198
    movs r2, #19
1:  movs r3, #30
2:  strh r1, [r0]
    adds r0, #2
    adds r1, #1
    cmp r1, r4
    bne 3f
    adds r1, #0x85                    @ 0x198 → 0x21D
3:  subs r3, #1
    bne 2b
    adds r0, #4                       @ 見えない列 30・31
    subs r2, #1
    bne 1b
0:  bl frame                      @ 呼んだときの START が離されるまで待つ
    bne 0b

page:
    ldr r0, [sp, #LEFT]
    subs r0, #1
    bmi done
    str r0, [sp, #LEFT]
    ldr r7, =CHAR_BASE + 0x38 * 32    @ r7: 描くタイル
    ldr r5, [sp, #ADDR]               @ r5: 読むアドレス
    movs r6, #0                       @ r6: 行
row:
    mov r4, sp                        @ 行の 236 バイトを BUF に
    movs r3, #236
    cmp r6, #0
    bne 2f
    ldr r0, [sp, #ADDR]               @ 1 行目の始め: アドレスと、その反転（4 バイトずつ、下から）
    mvns r1, r0
    stmia r4!, {r0, r1}
    subs r3, #8
2:  ldrb r0, [r5]
    adds r5, #1
    strb r0, [r4]
    adds r4, #1
    subs r3, #1
    bne 2b
    @ s1, s2
    mov r4, sp
    ldr r2, [sp, #ADDR]
    lsrs r1, r2, #16                  @ s1 の始め = ページの先頭アドレスの上 16 ビット               @ s2 の始め = ページの先頭アドレス（途中の絵で別のページの行が混ざっても分かる）
    movs r3, #236
3:  ldrb r0, [r4]
    adds r4, #1
    adds r1, r0
    adds r2, r1
    subs r3, #1
    bne 3b
    strh r1, [r4, #0]                 @ BUF+236 は 4 の倍数
    strh r2, [r4, #2]
    @ 描く: 120 組の 2 バイト → 1 組 = タイルの 2 ドット行（同じ語を 2 回）
    mov r4, sp
    movs r3, #120
4:  ldrb r0, [r4]
    ldrb r1, [r4, #1]
    adds r4, #2
    lsls r1, r1, #16
    orrs r0, r1                       @ r0 = B0 | B1<<16
    @ 各バイト b → (b>>4)*0x11 | (b&15)*0x11<<8 を、2 バイトまとめて
    ldr r2, =0x00F000F0
    lsrs r1, r2, #4                   @ 0x000F000F
    ands r2, r0
    lsrs r2, r2, #4                   @ 上の 4 ビット（2 つ）
    ands r1, r0
    lsls r1, r1, #8                   @ 下の 4 ビット（2 つ）を 8 ビット上へ
    orrs r1, r2                       @ 各 16 ビット = hi | lo<<8
    lsls r0, r1, #4
    orrs r0, r1                       @ ×0x11
    stmia r7!, {r0}
    stmia r7!, {r0}
    ldr r2, =CHAR_BASE + 0x198 * 32   @ タイル 0x197 の次は 0x21D
    cmp r7, r2
    bne 5f
    ldr r7, =CHAR_BASE + 0x21D * 32
5:  subs r3, #1
    bne 4b
    adds r6, #1
    cmp r6, #19
    blo row
    str r5, [sp, #ADDR]
    ldr r4, [sp, #FPP]
6:  bl frame
    bne done
    subs r4, #1
    bgt 6b
    b page

done:
    ldr r3, =0x04000000
    ldr r0, [sp, #DISP]
    strh r0, [r3]
    ldr r0, [sp, #BD]
    bl setbd
    ldr r0, =CHAR_BASE + 0x38 * 32    @ 使ったタイルを 0 に戻す（実機で 0 だった）
    movs r1, #11
    lsls r1, r1, #8                   @ 352 × 8 語
    bl cleartiles
    ldr r0, =CHAR_BASE + 0x21D * 32
    movs r1, #109
    lsls r1, r1, #4                   @ 218 × 8 語
    bl cleartiles
    ldr r0, =BG0_MAP                  @ 画面を白に（v2 が描かない所が残らないように）
    ldr r1, =0xF08F
    movs r2, #5
    lsls r2, r2, #7                   @ 640 マス
    bl fill
    ldr r0, [sp, #ADDR]
    add sp, #FRAME_SZ
    pop {r4-r7, pc}

@ cleartiles: r0 から r1 語を 0 に
cleartiles:
    movs r2, #0
7:  stmia r0!, {r2}
    subs r1, #1
    bne 7b
    bx lr

@ fill: r0 から r2 マスを r1 で埋める
fill:
    strh r1, [r0]
    adds r0, #2
    subs r2, #1
    bne fill
    bx lr

@ setbd: 背景色を r0 にする（PLTT_F と画面。PLTT_U は使われないので触らない）
setbd:
    ldr r3, =PLTT_F
    strh r0, [r3]
    ldr r3, =0x05000000
    strh r0, [r3]
    bx lr

@ frame: 1 フレーム待ってキーを読む。START が押されていれば Z=0。r0-r3 を壊す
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
