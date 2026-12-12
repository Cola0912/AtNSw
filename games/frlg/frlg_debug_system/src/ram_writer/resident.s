@ resident — L+R+SELECT で hexpad v2 を呼ぶ常駐コード（Switch 版 FRLG 日本語版向け、自作）
@
@ 置き場所: 使われていない IWRAM（実機では 0x03004864。384 バイト空いている）。
@ 割り込みの表 gIntrTable[4]（VBlank、0x03002740）を `resident+1` に書き換えて仕掛ける。
@   - 毎フレーム、まず元の VBlank 処理（0x0800071D）をそのまま呼ぶ。
@   - そのあと B+SELECT が 2 つとも 90 フレーム（1.5 秒）押されたままなら、gMain.callback1 を resident_tramp に差し替える。
@     短い押しを数えないのは、v2 自身の入力（1 バイト = ボタンの組）や会話送りの B 連打で開かないようにするため。
@     L と R を使わないのは、このセーブのボタンモードではどちらもヘルプ画面を開いてしまうから。
@   - TRACE を定義して組み立てると、v2 が動いていない毎フレーム、RNG_ADDR の 4 バイトを
@     TRACE_BASE〜TRACE_END の輪っかに書く（trace_ptr が 0 のときは書かない）。乱数の消費を測るため。
@     callback1 が ROM（0x08......）を指しているときだけ。すでに v2 が動いている間は何もしない。
@   - resident_tramp は本編の繰り返しの中から呼ばれる。まず callback1 を元に戻し（1 回だけ動く）、
@     gSaveBlock1Ptr+0x3624 の先頭が push 命令（2 バイト目が 0xB5）であることを確かめてから v2 を呼ぶ。
@
@ 割り込みの中なので r0〜r3 だけを使う（IntrMain は System モードに切り替えてから呼ぶので、積み場所は本編と同じ）。
@ 戻りは必ず bx。ARM7TDMI の pop {pc} は Thumb 状態のままなので、ARM の呼び元（IntrMain）に戻れずに固まる
@ （2026-12-11 に実機で固めた）。
@ セーブには残らない（RAM だけ）。リセットすると消える。
@ 外部: KEYINPUT（0x04000130）, GMAIN（gMain.callback1 = 0x030022E0）, SB1PTR（gSaveBlock1Ptr = 0x03004238）,
@       ORIG_VBLANK（元の VBlank 処理。Thumb なので奇数）

    .syntax unified
    .thumb
    .text
    .align 2
    .global resident
    .global resident_tramp

    .equ V2_OFF, 0x3624               @ gSaveBlock1Ptr から v2 本体までの差
    .equ KEYS, 0x0006                 @ B(0x002) | SELECT(0x004)。押されていると 0
    .equ HOLD, 90                     @ 押しっぱなし 90 フレーム（1.5 秒）で開く

resident:
    push {lr}
    ldr r3, =ORIG_VBLANK
    bl callr3                         @ 元の VBlank 処理
    ldr r0, =state
    ldr r1, [r0]
    cmp r1, #0
    bne 9f                            @ v2 が動いている間は何もしない
.ifdef ABILITY
    @ --- 戦闘中、こちらの場のポケモンが ABILITY_SPECIES なら特性を ABILITY_ID にする ---
    @ Gen 3 は特性をポケモンのデータに持たず、ROM の種族表から引く（gBaseStats+0x16）。
    @ ROM は書けないので、戦闘用の作業領域 gBattleMons[0].ability（+0x20）を毎フレーム上書きする。
    @ 種族が一致したときだけ触るので、戦闘外や他のポケモンのときは何もしない。
    ldr r0, =BATTLE_MONS
    ldrh r1, [r0]
    ldr r2, =ABILITY_SPECIES
    cmp r1, r2
    bne 4f
    adds r0, #0x20                    @ Thumb の strb は +31 までなので先に足す
    movs r1, #ABILITY_ID
    strb r1, [r0]
4:
.endif
.ifdef TRACE
    @ --- 種の記録（輪っか）。trace_ptr が 0 の間は記録しない ---
    ldr r0, =trace_ptr
    ldr r1, [r0]
    cmp r1, #0
    beq 6f
    ldr r2, =RNG_ADDR
    ldr r2, [r2]
    stmia r1!, {r2}
    ldr r2, =TRACE_END
    cmp r1, r2
    bne 5f
    ldr r1, =TRACE_BASE
5:  str r1, [r0]
6:
.endif
    ldr r0, =KEYINPUT
    ldrh r0, [r0]
    ldr r1, =KEYS
    tst r0, r1
    ldr r0, =held
    bne 8f                            @ 3 つとも押されてはいない → 数え直し
    ldr r1, [r0]
    adds r1, #1
    str r1, [r0]
    cmp r1, #HOLD
    bne 9f                            @ HOLD フレーム続いたときだけ（v2 の入力は 1 回 5 フレームほど）
    ldr r1, =GMAIN
    ldr r0, [r1]
    ldr r2, =FIELD_CB1
    cmp r0, r2
    bne 9f                            @ フィールド（CB1_Overworld）以外では開かない
    ldr r2, =saved
    str r0, [r2]
    ldr r0, =resident_tramp + 1
    str r0, [r1]                      @ 次のフレームから tramp が呼ばれる
    b 9f
8:  movs r1, #0
    str r1, [r0]
9:  pop {r3}
    bx r3                             @ 呼び元（IntrMain）は ARM。ARM7TDMI の pop {pc} は Thumb のままなので使えない

callr3:
    bx r3

    .align 2
resident_tramp:                       @ gMain.callback1 として呼ばれる
    push {lr}
    ldr r0, =saved
    ldr r0, [r0]
    ldr r1, =GMAIN
    str r0, [r1]                      @ 元の callback1 に戻す（仕掛けは 1 回で外れる）
    ldr r0, =state
    movs r1, #1
    str r1, [r0]                      @ 動作中の印
.ifdef TARGETW
    ldr r0, =target                   @ 呼び先の差し替え（0 なら今までどおり v2 を探す）
    ldr r3, [r0]
    cmp r3, #0
    beq 2f
    bl callr3
    b 1f
2:
.endif
.ifdef CALL_ADDR
    ldr r3, =CALL_ADDR                @ 呼び先を組み立て時に固定
    bl callr3
.else
.ifdef SB2_OFF
    ldr r0, =SB2PTR                   @ 新方式: SaveBlock2 の中の stage1 を呼ぶ
    ldr r0, [r0]
    ldr r1, =SB2_OFF
.else
    ldr r0, =SB1PTR
    ldr r0, [r0]
    ldr r1, =V2_OFF
.endif
    adds r0, r0, r1
    ldrb r1, [r0, #1]
    cmp r1, #0xB5                     @ v2 の先頭が push 命令か
    bne 1f
    adds r0, #1
    movs r3, r0
    bl callr3                         @ v2（閉じるまで戻らない）
.endif
1:  ldr r0, =state
    movs r1, #0
    str r1, [r0]
    pop {r3}
    bx r3

    .align 2
    .pool
saved:
    .word 0                           @ 差し替える前の callback1
state:
    .word 0                           @ 0 = 待ち、1 = v2 が動いている
held:
    .word 0                           @ 2 つとも押されたまま何フレーム経ったか
.ifdef TARGETW
target:
    .word 0                           @ 0 以外なら、v2 の代わりにこの番地を呼ぶ（Thumb ビット込み）
.endif
.ifdef TRACE
trace_ptr:
    .word 0                           @ 次に書く場所。0 なら記録しない（v2 から書いて始める）
.endif
