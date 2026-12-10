@ hexpad2 — Claude が操作するための読み書きエディタ v2（Switch 版 FRLG 日本語版向け、自作）
@
@ 呼び方は v1 と同じ（関数として呼ぶ。終わると r0=0 を返す）。位置に依存しない。
@ 外部のアドレスはビルド時に --defsym で渡す: AddWindow, ReadKeys, RemoveWindow, CopyBgTilemapBufferToVram,
@   gMain, BG0_MAP,
@   TILE_C（色のマス 0x8F・色の表 14 のタイル項目 = 0xE08F）, CHAR_C（色のマスのタイルの VRAM）, PLTT_U・PLTT_F（色の表の写し元 2 つ）
@
@ 入力（1 回の押下で 1 バイト。実機では逆向きの十字キーが打ち消されるので使わない: RESEARCH.md）
@   十字キーが押されたら 2 フレーム待ってから押されているボタンを読む（同時押しが 1 フレームずれても拾う）。
@   次の入力は、十字キーを一度離してから。
@   バイト = 方向(0-7) | A<<3 | B<<4 | R<<5 | L<<6 | SELECT<<7
@     方向: ↑0 ↗1 →2 ↘3 ↓4 ↙5 ←6 ↖7
@   START も押されていればコマンド（同じバイトの値）、なければ入力欄（16 バイト）に足す。
@ コマンド:
@   00 終わる          01 入力欄を消す        02 アドレス = 入力欄の 4 バイト（リトル）
@   03 次のページ      04 前のページ
@   05 0 の所に書く: いまのアドレスから入力欄の n バイトが全部 0 なら書いて読み直す。アドレス += n
@   06 変更前を確かめて書く: 入力欄 = 前,後,前,後… 全部の「前」が合えば書いて読み直す。アドレス += n/2
@   07 ハッシュ: 入力欄の 4 バイト = 長さ。いまのアドレスからの FNV-1a 32 ビットを「値」に出す
@   08 呼ぶ: 入力欄の 16 バイト = r0〜r3。いまのアドレス|1 を呼び、戻りの r0 を「値」に出す
@   09 写す: 入力欄の 8 バイト = 元のアドレス, 長さ。いまのアドレスへ写して比べる
@   書く・写すのは RAM（0x02xxxxxx・0x03xxxxxx）だけ。呼ぶのは 0x02・0x03・0x08 だけ。
@ 画面（30×20 マス）:
@   0 行目: アドレス 8 けた _ 入力の個数 2 けた _ 結果 2 けた _ 値 8 けた
@   1 行目: 入力欄 0〜11、2 行目: 入力欄 12〜15
@   3〜19 行目: [行アドレスの下 4 けた] [12 バイト] [12 バイトの和]（1 画面 204 バイト）
@   全部 16 色のマス（1 マス = 4 ビット）。0 は白（色の表 15 の 1 番）、1〜F は色の表 14 の 1〜15 番。
@   開いている間だけ色の表 14 を借りる（写し元 2 つと画面の色の表。終わるときに戻す）
@ 結果: 00 なし / AD アドレス / 0A 書いた / 4A ハッシュ / CA 呼んだ / C0 写した
@       E0 十字キーが変 / BF 入力欄がいっぱい / EC 個数が違う / EA 書けない場所 / EE 変更前が違う / EF 読み直しが違う
@       EB 知らないコマンド
@
@ 置き方は v1 と同じ: 前半 .hp_a を SB2+0xB20、後半 .hp_b を SB2+0xE18（間は flag3 の完成版エディタ）。
@ 状態は自分のスタックに置く: [sp+0..15] 入力欄, [16] 個数, [17] 結果, [18] 離した印, [19] 窓, [20..23] 値,
@   [24..55] 色の表 14 の元（PLTT_F から。PLTT_U と画面の色の表にも同じものを戻す）

    .syntax unified
    .thumb
    .section .hp_a, "ax"
    .align 2
    .global hexpad
hexpad:
    push {r4-r7, lr}
    mov r0, r8
    push {r0}
    sub sp, #56
    mov r6, sp
    movs r0, #0
    movs r1, #0
1:  str r0, [r6, r1]
    adds r1, #4
    cmp r1, #24
    blo 1b
    adr r0, tmpl
    ldr r3, =AddWindow
    bl callr3
    cmp r0, #0xFF
    bne 2f
    b ret0
2:  strb r0, [r6, #19]
    @ 色の表 14 を取っておいて（PLTT_F から）、3 か所に 16 色を入れる
    ldr r0, =PLTT_F + 0x1C0
    movs r1, r6
    adds r1, #24
    bl copy32
    adr r0, pal16
    bl pal3
    bl frame                      @ 窓の字の転送が済むのを待つ（済んだ後で色のタイルを描く）
    bl frame
    movs r4, #2
    lsls r4, r4, #24              @ r4: アドレス
    bl clearscreen
    b draw

@ 1 フレーム待ってキーを読む。r0 = heldKeys
frame:
    push {lr}
    svc 5
    ldr r3, =ReadKeys
    bl callr3
    ldr r3, =gMain
    ldrh r0, [r3, #0x2C]
    pop {pc}

loop:
    bl frame
    lsls r1, r0, #24
    lsrs r1, r1, #28              @ 十字キー
    bne 1f
    movs r2, #1
    strb r2, [r6, #18]            @ 離した
    b loop
1:  ldrb r2, [r6, #18]
    cmp r2, #0
    beq loop
    movs r2, #0
    strb r2, [r6, #18]
    bl frame
    bl frame
    movs r7, r0                   @ r7: 2 フレーム後のボタン
    lsls r1, r0, #24
    lsrs r1, r1, #28
    adr r2, dirtab
    ldrb r1, [r2, r1]
    cmp r1, #8
    blo 2f
    movs r1, #0xE0
    b setres
2:  lsls r2, r7, #30              @ A,B → 3,4
    lsrs r2, r2, #30
    lsls r2, r2, #3
    orrs r1, r2
    lsrs r2, r7, #8               @ R,L → 5,6
    lsls r2, r2, #30
    lsrs r2, r2, #25
    orrs r1, r2
    lsls r2, r7, #29              @ SELECT → 7
    lsrs r2, r2, #31
    lsls r2, r2, #7
    orrs r1, r2
    movs r2, #8                   @ START
    tst r7, r2
    bne command
    ldrb r2, [r6, #16]
    cmp r2, #16
    bhs 3f
    strb r1, [r6, r2]
    adds r2, #1
    strb r2, [r6, #16]
    movs r1, #0
    b setres
3:  movs r1, #0xBF
setres:                           @ r1 = 結果（入力欄は残す）
    strb r1, [r6, #17]
    b draw
okclear:                          @ r1 = 結果、入力欄を消す
    strb r1, [r6, #17]
    movs r0, #0
    str r0, [r6, #0]
    str r0, [r6, #4]
    str r0, [r6, #8]
    str r0, [r6, #12]
    strb r0, [r6, #16]
    b draw
bad_count:
    movs r1, #0xEC
    b setres
bad_area:
    movs r1, #0xEA
    b setres

command:
    ldrb r5, [r6, #16]            @ r5: 入力の個数
    cmp r1, #0
    bne 1f
    b exit
1:  cmp r1, #1
    bne 1f
    movs r1, #0
    b okclear
1:  cmp r1, #2
    bne 1f
    cmp r5, #4
    bne bad_count
    ldr r4, [r6, #0]
    movs r1, #0xAD
    b okclear
1:  cmp r1, #3
    bne 1f
    adds r4, #204
    movs r1, #0
    b setres
1:  cmp r1, #4
    bne 1f
    subs r4, #204
    movs r1, #0
    b setres
1:  cmp r1, #5
    beq c_wz
    cmp r1, #6
    beq c_wp
    cmp r1, #7
    beq c_hash
    cmp r1, #8
    beq c_call
    cmp r1, #9
    bne 1f
    b c_copy
1:  movs r1, #0xEB
    b setres

@ ramok: r0 = アドレス, r1 = 長さ（1 以上）。0x02/0x03 の中なら Z=1（beq で通る）
ramok:
    cmp r1, #0
    beq 9f
    adds r1, r0, r1
    subs r1, #1
    lsrs r0, r0, #24
    lsrs r1, r1, #24
    subs r0, #2
    subs r1, #2
    cmp r0, #1
    bhi 9f
    cmp r1, #1
    bhi 9f
    cmp r0, r0
    bx lr
9:  movs r0, #1                   @ Z=0 にする
    cmp r0, #0
    bx lr

c_wz:                             @ 0 の所に書く
    movs r0, r4
    movs r1, r5
    bl ramok
    bne bad_area
    movs r2, #0
1:  ldrb r0, [r4, r2]
    cmp r0, #0
    bne bad_old
    adds r2, #1
    cmp r2, r5
    blo 1b
    movs r2, #0
2:  ldrb r0, [r6, r2]
    strb r0, [r4, r2]
    ldrb r1, [r4, r2]
    cmp r0, r1
    bne bad_verify
    adds r2, #1
    cmp r2, r5
    blo 2b
    adds r4, r4, r5
    movs r1, #0x0A
    b okclear
bad_old:
    movs r1, #0xEE
    b setres
bad_verify:
    movs r1, #0xEF
    b setres

c_wp:                             @ 変更前を確かめて書く
    lsrs r5, r5, #1               @ r5: 書くバイト数
    bcs bad_count2
    beq bad_count2
    movs r0, r4
    movs r1, r5
    bl ramok
    bne bad_area
    movs r2, #0
1:  ldrb r0, [r4, r2]
    lsls r3, r2, #1
    ldrb r1, [r6, r3]
    cmp r0, r1
    bne bad_old
    adds r2, #1
    cmp r2, r5
    blo 1b
    movs r2, #0
2:  lsls r3, r2, #1
    adds r3, #1
    ldrb r0, [r6, r3]
    strb r0, [r4, r2]
    ldrb r1, [r4, r2]
    cmp r0, r1
    bne bad_verify
    adds r2, #1
    cmp r2, r5
    blo 2b
    adds r4, r4, r5
    movs r1, #0x0A
    b okclear
bad_count2:
    b bad_count

c_hash:                           @ FNV-1a 32
    cmp r5, #4
    bne bad_count2
    ldr r5, [r6, #0]              @ 長さ
    ldr r0, =0x811C9DC5
    ldr r1, =0x01000193
    movs r2, #0
    cmp r5, #0
    beq 2f
1:  ldrb r3, [r4, r2]
    eors r0, r3
    muls r0, r1
    adds r2, #1
    cmp r2, r5
    blo 1b
2:  str r0, [r6, #20]
    movs r1, #0x4A
    b okclear

c_call:                           @ いまのアドレスを呼ぶ
    cmp r5, #16
    bne bad_count2
    lsrs r0, r4, #24
    cmp r0, #8
    beq 1f
    subs r0, #2
    cmp r0, #1
    bhi bad_area2
1:  movs r7, #1
    orrs r7, r4
    ldr r0, [r6, #0]
    ldr r1, [r6, #4]
    ldr r2, [r6, #8]
    ldr r3, [r6, #12]
    bl callr7
    str r0, [r6, #20]
    movs r1, #0xCA
    b okclear
bad_area2:
    b bad_area

c_copy:                           @ 写す
    cmp r5, #8
    bne bad_count2
    ldr r5, [r6, #4]              @ 長さ
    movs r0, r4
    movs r1, r5
    bl ramok
    bne bad_area2
    ldr r7, [r6, #0]              @ 元
    movs r2, #0
1:  ldrb r0, [r7, r2]
    strb r0, [r4, r2]
    adds r2, #1
    cmp r2, r5
    blo 1b
    movs r2, #0
2:  ldrb r0, [r7, r2]
    ldrb r1, [r4, r2]
    cmp r0, r1
    bne 3f
    adds r2, #1
    cmp r2, r5
    blo 2b
    movs r1, #0xC0
    b okclear
3:  b bad_verify

callr3:
    bx r3
callr7:
    bx r7

    .align 2
tmpl:   .byte 0, 2, 3, 0x11, 3, 0x0F, 0x8F, 0x00      @ 窓（flag3 と同じ）
pal16:  .hword 0, 0x0000, 0x001F, 0x03E0, 0x7C00, 0x03FF, 0x7FE0, 0x7C1F   @ -, 黒, 赤, 緑, 青, 黄, 水色, 赤紫
        .hword 0x4210, 0x0010, 0x0200, 0x4000, 0x021F, 0x7C10, 0x03F0, 0x7E00   @ 灰, 暗い赤, 暗い緑, 暗い青, 橙, 紫, 黄緑, 空色
dirtab: .byte 0xFF, 2, 6, 0xFF, 0, 1, 7, 0xFF, 4, 3, 5, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF   @ →1 ←2 ↑4 ↓8 → 方向
    .align 2
    .ltorg

    .section .hp_b, "ax"
    .align 2
draw:
    @ 色のマスのタイル: 0x8F+k を k で塗る（0 は 1 で塗り、色の表 15 で白）
    ldr r0, =CHAR_C
    movs r1, #0
1:  movs r2, r1
    bne 2f
    movs r2, #1
2:  ldr r3, =0x11111111
    muls r2, r3
    movs r3, #8
3:  stmia r0!, {r2}
    subs r3, #1
    bne 3b
    adds r1, #1
    cmp r1, #16
    blo 1b
    ldr r7, =BG0_MAP
    movs r2, r7
    movs r0, r4
    movs r1, #8
    bl hexn
    adds r2, #2
    ldrb r0, [r6, #16]
    movs r1, #2
    bl hexn
    adds r2, #2
    ldrb r0, [r6, #17]
    movs r1, #2
    bl hexn
    adds r2, #2
    ldr r0, [r6, #20]
    movs r1, #8
    bl hexn
    @ 1・2 行目: 入力欄
    movs r2, r7
    adds r2, #0x40
    movs r5, #0
1:  cmp r5, #12
    bne 2f
    movs r2, r7
    adds r2, #0x80
2:  ldrb r0, [r6, r5]
    movs r1, #2
    bl hexn
    adds r5, #1
    cmp r5, #16
    blo 1b
    @ 3〜19 行目
    adds r7, #0x80
    push {r4}
    movs r5, #17
row:
    adds r7, #0x40
    movs r2, r7
    movs r0, r4
    movs r1, #4
    bl hexn
    movs r0, #0
    mov r12, r0
    movs r0, #12
    mov r8, r0
col:
    ldrb r0, [r4]
    add r12, r0
    adds r4, #1
    movs r1, #2
    bl hexn
    mov r0, r8
    subs r0, #1
    mov r8, r0
    bne col
    mov r0, r12
    movs r1, #2
    bl hexn
    subs r5, #1
    bne row
    pop {r4}
    b loop

exit:
    movs r0, r6                   @ 色の表 14 を 3 か所とも戻す
    adds r0, #24
    bl pal3
    ldrb r0, [r6, #19]
    ldr r3, =RemoveWindow
    bl callr3b
    movs r0, #0
    ldr r3, =CopyBgTilemapBufferToVram
    bl callr3b
ret0:
    add sp, #56
    pop {r0}
    mov r8, r0
    movs r0, #0
    pop {r4-r7, pc}

@ hexn: r0 の下位 r1 けたを r2 の位置から色のマスで書く。r2 は書いた後ろを返す。r0, r1, r3 を壊す
hexn:
    ldr r3, =TILE_C
    push {r4, r5}
    lsls r4, r1, #2
1:  subs r4, #4
    movs r5, r0
    lsrs r5, r5, r4
    lsls r5, r5, #28
    lsrs r5, r5, #28
    bne 2f
    movs r5, #1                   @ 0: 色の表 15 の白にする（+0x1000）
    lsls r5, r5, #12
2:  adds r5, r3
    strh r5, [r2]
    adds r2, #2
    cmp r4, #0
    bgt 1b
    pop {r4, r5}
    bx lr

clearscreen:
    ldr r0, =BG0_MAP
    ldr r1, =TILE_C + 0x1000      @ 空きは白（0 と同じ）
    movs r2, #20
2:  movs r3, #30
3:  strh r1, [r0]
    adds r0, #2
    subs r3, #1
    bne 3b
    adds r0, #4
    subs r2, #1
    bne 2b
    bx lr

callr3b:
    bx r3

@ copy32: r0 から r1 へ 32 バイト（4 の倍数の位置）。r0-r3 を壊す
@ pal3: r0 の 32 バイトを色の表 14 の 3 か所（PLTT_U, PLTT_F, 画面）に入れる
pal3:
    push {r4, r5, lr}
    movs r4, r0
    adr r5, paldst
1:  movs r0, r4
    ldmia r5!, {r1}
    cmp r1, #0
    beq 2f
    bl copy32
    b 1b
2:  pop {r4, r5, pc}
    .align 2
paldst: .word PLTT_U + 0x1C0, PLTT_F + 0x1C0, 0x050001C0, 0

copy32:
    movs r3, #8
1:  ldmia r0!, {r2}
    stmia r1!, {r2}
    subs r3, #1
    bne 1b
    bx lr
    .align 2
    .ltorg
hexpad_end:
