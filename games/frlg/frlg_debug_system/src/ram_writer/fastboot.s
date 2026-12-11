@ fastboot — PC から高速にプログラムを受け取り、検証してから置く／実行する（Phase 8-2）
@
@ hexpad v2 のコマンド 08（呼ぶ）から呼ぶ。位置に依存しない。fastin の受信部をそのまま使う。
@ 外から渡す値（--defsym）: ReadKeys, GMAIN
@
@ 入口は 2 つ
@   fastin   r0=書き込み先, r1=個数, r2=フレーム上限(0→3600), r3=未使用 → r0=受け取った数
@            生のまま受け取るだけ。検証は呼ぶ側（v2 のコマンド 07）で行う。
@   fastboot r0=仮置き場, r1=仮置き場の大きさ, r2=フレーム上限(0→3600), r3=未使用
@            ヘッダーつきで受け取り、ハッシュが合ったときだけ写す／呼ぶ。
@
@ fastboot が受け取る並び（ヘッダー 12 バイト＋本体 n バイト）
@   [0..1]  n      本体のバイト数（1〜65535）
@   [2..3]  flags  ビット 0 = dest へ写す、ビット 1 = dest|1 を呼ぶ
@   [4..7]  dest   写す先／呼ぶ番地（0x02xxxxxx・0x03xxxxxx のみ）
@   [8..11] hash   本体の FNV-1a 32 ビット
@   [12..]  本体
@
@ 戻り値（v2 の「値」に出る）
@   成功: 呼んだときは呼び先の戻り値、そうでなければ n
@   E0000001 引数が変 / E0000002 ヘッダーが届かない / E0000003 n が変 /
@   E0000004 本体が届かない / E0000005 ハッシュが合わない / E0000006 写す先が範囲外
@
@ 守っていること
@   ハッシュが合うまで仮置き場の外には 1 バイトも書かない（途中までのプログラムを実行しない）。
@   仮置き場・写す先はどちらも 0x02xxxxxx / 0x03xxxxxx の中だけ（先頭と末尾の両方を検査）。
@   取りこぼして届かないときはフレーム上限で戻る（PC 側は送るのをやめれば打ち切れる）。

    .syntax unified
    .thumb
    .section .text
    .align 2

@ ---------------------------------------------------------------- 引数なしの入口（常駐コード／RamScript 用）
@ 先頭が push（バイト 1 = 0xB5）なので、常駐コードの「先頭が push か」の検査を通る。
@ 既定値は組み立て時に渡す（AUTO_STAGE・AUTO_SIZE・AUTO_BUDGET）。
    .global fastboot_auto
fastboot_auto:
    push {r4-r7, lr}
    ldr r0, =AUTO_STAGE
    ldr r1, =AUTO_SIZE
    ldr r2, =AUTO_BUDGET
    movs r3, #0
    bl fastboot
    pop {r4-r7, pc}

@ ---------------------------------------------------------------- 生で受け取るだけ
    .global fastin
fastin:
    push {r4-r7, lr}
    movs r4, r0                   @ 書き込み先
    movs r5, r1                   @ 個数
    bl chk_range                  @ r0 = 0 なら良い
    cmp r0, #0
    bne 8f
    cmp r2, #0
    bne 1f
    ldr r2, =3600
1:  bl sync_phase                 @ r0 = 位相, r2 = 残りフレーム
    movs r3, r0
    movs r0, r4
    movs r1, r5
    bl recv_bytes                 @ r0 = 受け取った数
    pop {r4-r7, pc}
8:  movs r0, #0
    pop {r4-r7, pc}

@ ---------------------------------------------------------------- ヘッダーつきで受け取る
    .global fastboot
fastboot:
    push {r4-r7, lr}
    sub sp, #8
    str r0, [sp, #0]              @ 仮置き場
    str r1, [sp, #4]              @ 大きさ
    cmp r1, #13
    blo bad1
    bl chk_range                  @ r0 = 0 なら良い
    cmp r0, #0
    bne bad1
    ldr r0, [sp, #0]
    cmp r2, #0
    bne 1f
    ldr r2, =3600
1:  bl sync_phase                 @ r0 = 位相, r2 = 残りフレーム
    movs r3, r0
    ldr r0, [sp, #0]
    movs r1, #12
    bl recv_bytes                 @ ヘッダー 12 バイト
    cmp r0, #12
    bne bad2
    ldr r4, [sp, #0]
    ldrh r5, [r4, #0]             @ r5 = n
    cmp r5, #0
    beq bad3
    ldr r0, [sp, #4]
    subs r0, #12
    cmp r5, r0
    bhi bad3                      @ 仮置き場に入らない
    movs r3, r2                   @ 位相（recv_bytes が r2 に返す）
    movs r2, r1                   @ 残りフレーム（同 r1）
    movs r0, r4
    adds r0, #12
    movs r1, r5
    bl recv_bytes
    cmp r0, r5
    bne bad4
    @ --- FNV-1a で本体を確かめる ---
    movs r0, r4
    adds r0, #12
    movs r1, r5
    bl fnv1a                      @ r0 = ハッシュ
    ldr r1, [r4, #8]
    cmp r0, r1
    bne bad5
    @ --- 写す／呼ぶ ---
    ldrh r6, [r4, #2]             @ flags
    ldr r7, [r4, #4]              @ dest
    movs r0, #3
    tst r6, r0
    beq done_n                    @ どちらもしない
    movs r0, r7
    movs r1, r5
    bl chk_range                  @ 写す先・呼ぶ先の検査
    cmp r0, #0
    bne bad6
    movs r0, #1
    tst r6, r0
    beq 2f
    movs r0, r4
    adds r0, #12                  @ 元
    movs r1, r7                   @ 先
    movs r2, r5
3:  ldrb r3, [r0]
    strb r3, [r1]
    adds r0, #1
    adds r1, #1
    subs r2, #1
    bne 3b
2:  movs r0, #2
    tst r6, r0
    beq done_n
    movs r3, r7
    adds r3, #1                   @ Thumb
    movs r0, #0
    movs r1, #0
    movs r2, #0
    bl callr3
    b done_r0

done_n:
    movs r0, r5
done_r0:
    add sp, #8
    pop {r4-r7, pc}

bad1: movs r0, #1
      b bad_n
bad2: movs r0, #2
      b bad_n
bad3: movs r0, #3
      b bad_n
bad4: movs r0, #4
      b bad_n
bad5: movs r0, #5
      b bad_n
bad6: movs r0, #6
bad_n:
    ldr r1, =0xE0000000
    orrs r0, r1
    add sp, #8
    pop {r4-r7, pc}

@ ---------------------------------------------------------------- 部品
@ chk_range: r0 = 先頭, r1 = 長さ。0x02・0x03 の中なら r0=0、外なら r0=1。r3 を壊す
chk_range:
    cmp r1, #0
    beq 1f
    lsrs r3, r0, #24
    subs r3, #2
    cmp r3, #1
    bhi 1f
    adds r3, r0, r1
    subs r3, #1
    lsrs r3, r3, #24
    subs r3, #2
    cmp r3, #1
    bhi 1f
    movs r0, #0
    bx lr
1:  movs r0, #1
    bx lr

@ sync_phase: 呼んだときのキー（コマンド 08 の押し）が離れるまで待つ。
@   入: r2 = 残りフレーム。出: r0 = 位相（0 か 8）, r2 = 残りフレーム
sync_phase:
    push {r4, lr}
    movs r4, r2
1:  bl read_keys                  @ r0 = heldKeys
    lsls r1, r0, #24
    lsrs r1, r1, #28
    beq 2f
    subs r4, #1
    bne 1b
2:  movs r1, #8
    ands r0, r1
    movs r2, r4
    pop {r4, pc}

@ recv_bytes: r0 = 書き込み先, r1 = 個数, r2 = フレーム上限, r3 = 位相
@   出: r0 = 受け取った数, r1 = 残りフレーム, r2 = 位相
recv_bytes:
    push {r4-r7, lr}
    movs r4, r0                   @ 書き込み先
    movs r5, r1                   @ 残り
    movs r6, r2                   @ 残りフレーム
    movs r7, r3                   @ 位相
    push {r0}                     @ 先頭を覚える
    cmp r5, #0
    beq 8f
1:  bl read_keys                  @ r0 = heldKeys
    movs r3, r0
    lsls r0, r3, #24
    lsrs r0, r0, #28
    adr r1, dirtab
    ldrb r0, [r1, r0]
    cmp r0, #8
    bhs 7f                        @ 方向が無い・逆向き → 丸ごと無視
    movs r1, #8
    ands r1, r3
    cmp r1, r7
    beq 7f                        @ 位相が変わっていない
    movs r7, r1
    lsls r0, r0, #5               @ 方向 → ビット 5〜7
    movs r1, #3
    ands r1, r3                   @ A, B
    orrs r0, r1
    lsrs r1, r3, #6
    movs r2, #0x0C
    ands r1, r2                   @ R, L
    orrs r0, r1
    movs r1, #4
    ands r1, r3
    lsls r1, r1, #2               @ SELECT
    orrs r0, r1
    strb r0, [r4]
    adds r4, #1
    subs r5, #1
    beq 8f
7:  subs r6, #1
    bne 1b
8:  pop {r0}
    subs r0, r4, r0               @ 受け取った数
    movs r1, r6
    movs r2, r7
    pop {r4-r7, pc}

@ read_keys: 1 フレーム待ってキーを読む。r0 = heldKeys。r1〜r3 を壊す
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
    push {r4-r6, lr}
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
    pop {r4-r6, pc}

callr3:
    bx r3

    .align 2
@ 十字キーの 4 ビット（→1 ←2 ↑4 ↓8）→ 方向 0〜7。無い・逆向きは 0xFF
dirtab: .byte 0xFF, 2, 6, 0xFF, 0, 1, 7, 0xFF, 4, 3, 5, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF
    .align 2
    .global fastboot_end
fastboot_end:
