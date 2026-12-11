@ stage1 — セーブに置く一段目。PC から二段目を受け取り、ハッシュが合ったときだけ実行する。
@
@ 引数なしで呼ばれる（常駐コードの踏み台、または RamScript から）。先頭が push なので
@ 常駐コードの「先頭が push 命令か」の検査を通る。位置に依存しない（どこに置いても動く）。
@ 組み立て時に渡す値: ReadKeys, GMAIN, S1_STAGE（二段目を置く所）, S1_MAX（その大きさ）, S1_BUDGET,
@ S1_CACHE（キャッシュの札 16 バイトの置き場）
@
@ キャッシュの札（20 バイト、PC が書く）
@   [0..3]   目印 'MAC1'（0x3143414D）
@   [4..7]   大きさ n（呼ぶときに r1 で渡す）
@   [8..11]  照合する長さ vlen（module の中で変わらない先頭の部分だけを見る。0 < vlen <= n）
@   [12..15] その範囲の FNV-1a
@   [16..19] 本体の番地（S1_STAGE でなければ認めない）
@ 入口でこの札を見て、**ハッシュが合ったときだけ**そのまま呼ぶ（転送しない）。
@ 札が無い・合わないときは今までどおり受け取る。札を消せば必ず転送になる。
@
@ 受け取る並び（ヘッダー 8 バイト＋本体 n バイト）
@   [0..1] n     本体のバイト数
@   [2..3] 予約（0）
@   [4..7] 本体の FNV-1a 32 ビット
@   [8..]  本体
@
@ 本体は S1_STAGE にそのまま置かれ、ハッシュが合ったときだけ S1_STAGE|1 を Thumb で呼ぶ。
@ 呼ぶときに r0 = S1_STAGE, r1 = n を渡す。戻り値はそのまま返す。
@ 合わなければ何もしない（E0000001〜3 を返す）。**検証に通らない物は絶対に実行しない。**
@
@ 1 スロットの作り: バイト = 方向<<5 | A | B<<1 | R<<2 | L<<3 | SELECT<<4、START が位相。
@ 方向が無い／逆向きのフレームは位相も触らず丸ごと無視する。

    .syntax unified
    .thumb
    .section .text
    .align 2

    .global stage1
stage1:
    push {r4-r7, lr}
    @ --- RAM に正しいモジュールが残っていれば、そのまま呼ぶ（キャッシュ）---
    ldr r4, =S1_CACHE
    ldr r0, [r4]
    ldr r1, =0x3143414D           @ 'MAC1'
    cmp r0, r1
    bne 5f
    ldr r1, [r4, #4]              @ n
    cmp r1, #0
    beq 5f
    ldr r2, =S1_MAX
    cmp r1, r2
    bhi 5f
    ldr r2, [r4, #8]              @ vlen
    cmp r2, #0
    beq 5f
    cmp r2, r1
    bhi 5f                        @ vlen > n は認めない
    ldr r0, [r4, #16]             @ 番地
    ldr r3, =S1_STAGE
    cmp r0, r3
    bne 5f                        @ 置き場以外の番地は認めない
    movs r1, r2
    bl fnv1a                      @ r0 = 先頭, r1 = vlen → r0 = ハッシュ
    ldr r1, [r4, #12]
    cmp r0, r1
    bne 5f
    ldr r0, =S1_STAGE
    movs r3, r0
    adds r3, #1                   @ Thumb
    ldr r1, [r4, #4]              @ r1 = n
    bl callr3
    pop {r4-r7, pc}

5:  ldr r4, =S1_STAGE             @ 書き込み先
    movs r5, #8                   @ まずヘッダー 8 バイト
    ldr r6, =S1_BUDGET
    movs r7, #0x10                @ 位相「まだ分からない」（最初のスロットは必ず受け取る）
    @ 呼び出しのキー（B+SELECT）で十字が押されていないことだけ確かめる
0:  bl read_keys
    lsls r0, r0, #24
    lsrs r0, r0, #28
    beq 1f
    subs r6, #1
    bne 0b
    b err1

1:  bl read_keys                  @ r0 = heldKeys
    movs r3, r0
    lsls r0, r3, #24
    lsrs r0, r0, #28
    adr r1, dirtab
    ldrb r0, [r1, r0]
    cmp r0, #8
    bhs 7f                        @ 方向が無い・逆向き → フレーム丸ごと無視
    movs r1, #8
    ands r1, r3
    cmp r1, r7
    beq 7f                        @ 位相が変わっていない
    movs r7, r1
    lsls r0, r0, #5
    movs r1, #3
    ands r1, r3
    orrs r0, r1                   @ A, B
    lsrs r1, r3, #6
    movs r2, #0x0C
    ands r1, r2
    orrs r0, r1                   @ R, L
    movs r1, #4
    ands r1, r3
    lsls r1, r1, #2
    orrs r0, r1                   @ SELECT
    strb r0, [r4]
    adds r4, #1
    subs r5, #1
    bne 7f
    @ --- 区切りに着いた ---
    ldr r0, =S1_STAGE
    subs r0, r4, r0
    cmp r0, #8
    bne 8f                        @ 本体まで受け取り終わった
    ldr r0, =S1_STAGE             @ ヘッダーを読む
    ldrh r5, [r0, #0]             @ n
    cmp r5, #0
    beq err2
    ldr r1, =S1_MAX
    subs r1, #8
    cmp r5, r1
    bhi err2                      @ 置き場に入らない
7:  subs r6, #1
    bne 1b
    b err1                        @ 時間切れ（途中までの物は実行しない）

8:  @ --- ハッシュを確かめる ---
    ldr r2, =S1_STAGE
    ldrh r1, [r2, #0]             @ n
    movs r0, r2
    adds r0, #8                   @ 本体の先頭
    bl fnv1a                      @ r0 = ハッシュ
    ldr r2, =S1_STAGE
    ldr r1, [r2, #4]
    cmp r0, r1
    bne err3
    @ --- 合った。二段目を呼ぶ（ヘッダーを外して先頭に詰める）---
    ldr r0, =S1_STAGE
    ldrh r1, [r0, #0]
    movs r2, r1
    movs r3, r0
    adds r3, #8
9:  ldrb r5, [r3]
    strb r5, [r0]
    adds r3, #1
    adds r0, #1
    subs r2, #1
    bne 9b
    ldr r0, =S1_STAGE
    movs r3, r0
    adds r3, #1                   @ Thumb
    ldr r1, =S1_STAGE
    ldrh r1, [r1, #0]
    bl callr3
    pop {r4-r7, pc}

err1: movs r0, #1
      b errn
err2: movs r0, #2
      b errn
err3: movs r0, #3
errn:
    ldr r1, =0xE0000000
    orrs r0, r1
    pop {r4-r7, pc}

@ read_keys: 1 フレーム待ってキーを読む。r0 = heldKeys
read_keys:
    push {lr}
    svc 5
    ldr r3, =ReadKeys
    bl callr3
    ldr r3, =GMAIN
    ldrh r0, [r3, #0x2C]
    pop {pc}

@ fnv1a: r0 = 先頭, r1 = 長さ → r0 = FNV-1a 32 ビット
fnv1a:
    push {r4, lr}
    ldr r2, =2166136261
    ldr r3, =16777619
    cmp r1, #0
    beq 2f
1:  ldrb r4, [r0]
    eors r2, r4
    muls r2, r3, r2
    adds r0, #1
    subs r1, #1
    bne 1b
2:  movs r0, r2
    pop {r4, pc}

callr3:
    bx r3

    .align 2
dirtab: .byte 0xFF, 2, 6, 0xFF, 0, 1, 7, 0xFF, 4, 3, 5, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF
    .align 2
    .pool
    .global stage1_end
stage1_end:
