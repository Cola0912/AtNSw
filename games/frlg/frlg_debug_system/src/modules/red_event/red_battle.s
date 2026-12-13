@ 初代レッド戦: RamScript の中から呼ばれ、e-Reader 型のトレーナー戦を始めて、相手の手持ちを 6 匹に差し替える。
@
@ 呼ばれ方（tools/red_event/module_builder.py が組む）:
@   スクリプト  callasm 0x081C73B1  A0 E1  <ここ>
@   ScrCmd_callasm（0x0806D00C）は ScriptReadWord のあと _call_via_r0 を呼ぶ。ScriptReadWord を出たとき
@   r2 = 引数の 3 バイト目の番地、r3 = ScriptContext（r1 は戻り先なので使えない。2026-12-13 エミュで固まって分かった）。
@   0x081C73B0 は ROM の _call_via_r2（bx r2）。引数の 3 バイト目を 4 バイト境界に置くので ARM で入り、
@   引数の残り 1C 08 と次の A0 E1 が 1 つの命令 0xE1A0081C（mov r0, r12, lsl r8。害なし）になる。
@   その次（下の entry）から、ARM で自分の番地を r1 に取り、Thumb に切り替える。
@
@ SaveBlock1 は戦闘に入るたびに 0〜124 バイト動く（SetSaveBlocksPointers）。だからこのコードは
@ どこに置かれても動くように書く（番地はすべて入口 r6 からの差か、固定の RAM・ROM の番地）。
@
@ 番地（switch_jp_fr、docs/red_event_research.md）
    .equ SB2PTR,          0x0300423C   @ gSaveBlock2Ptr
    .equ VAR_8004,        0x02036FF0   @ gSpecialVar_0x8004
    .equ START_SPECIAL,   0x080EB159   @ StartSpecialBattle（Thumb）
    .equ ENEMY_PARTY,     0x02023F88   @ gEnemyParty
    .equ EREADER_OFF,     0x4A0        @ SB2 の battleTower.ereaderTrainer
@ --defsym で渡すもの
@   HDR_OFF    入口から見た、e-Reader トレーナーの見出し（12 バイト）の位置
@   PARTY_OFF  SB2 の中の、レッドの手持ち（100 バイト × 数）の位置
@   PARTY_LEN  手持ちのバイト数
@   RESUME_OFF 入口から見た、戦闘のあとに続ける位置（waitstate の命令）
@   HOOK_OFF   入口から見た、戦闘中の常駐コード（battle_hook.s を HOOK_BASE で組んだもの）の位置
@   HOOK_LEN   その長さ（4 の倍数）
@   HOOK_BASE  常駐コードを写す先（EWRAM の空き。docs/ewram_free.md）
@   HOOK_ENTRY hook_vblank の番地（Thumb なので +1 済み）
@   HOOK_SAVED saved の番地
    .equ INTR_VBLANK,     0x03002740   @ gIntrTable の VBlank の口

    .text
    .arm
    .global entry
entry:
    sub     r1, pc, #8              @ r1 = entry（ARM の pc は 8 先を指す）
    add     r12, pc, #1             @ pc は entry+12 を指す → Thumb で entry+12 へ
    bx      r12

    .thumb
    .syntax unified
thumb_start:
    push    {r4-r7, lr}
    adds    r7, r3, #0              @ ScriptContext
    adds    r6, r1, #0              @ 入口の番地（スクリプトの中）

    @ e-Reader トレーナーの見出し（unk0・クラス・連勝数・名前 8・ID・EasyChat 18 語）を SB2 へ写す
    ldr     r0, =SB2PTR
    ldr     r0, [r0]
    ldr     r1, =EREADER_OFF
    adds    r1, r0, r1              @ 写し先
    ldr     r2, =HDR_OFF
    adds    r2, r6, r2              @ 写し元
    movs    r3, #0x34               @ 見出し 0x34 バイト（EasyChat の空の語まで）
1:  ldrb    r4, [r2]
    strb    r4, [r1]
    adds    r2, #1
    adds    r1, #1
    subs    r3, #1
    bne     1b

    @ VAR_0x8004 = 2（e-Reader トレーナー戦）
    ldr     r0, =VAR_8004
    movs    r1, #2
    strh    r1, [r0]

    @ StartSpecialBattle（相手の 3 匹を作り、画面の切り替えと曲を始める。戦闘はまだ始まらない）
    ldr     r2, =START_SPECIAL
    bl      call_r2

    @ 相手の手持ちを、SB2 に置いた 6 匹に差し替える（暗号・検査値つきの 100 バイトそのまま）
    ldr     r0, =SB2PTR
    ldr     r0, [r0]
    ldr     r1, =PARTY_OFF
    adds    r0, r0, r1              @ 写し元
    ldr     r1, =ENEMY_PARTY        @ 写し先
    ldr     r2, =PARTY_LEN
2:  ldrb    r3, [r0]
    strb    r3, [r1]
    adds    r0, #1
    adds    r1, #1
    subs    r2, #1
    bne     2b

    @ 戦闘中の常駐コードを入れる（すでに入っていたら、口を元に戻してから写し直す）
    ldr     r0, =INTR_VBLANK
    ldr     r5, [r0]
    ldr     r1, =HOOK_ENTRY
    cmp     r5, r1
    bne     3f
    ldr     r1, =HOOK_SAVED
    ldr     r5, [r1]
    str     r5, [r0]
3:  ldr     r1, =HOOK_BASE          @ 写し先
    ldr     r2, =HOOK_OFF
    adds    r2, r6, r2              @ 写し元
    ldr     r3, =HOOK_LEN
4:  ldr     r4, [r2]
    str     r4, [r1]
    adds    r2, #4
    adds    r1, #4
    subs    r3, #4
    bne     4b
    ldr     r1, =HOOK_SAVED
    str     r5, [r1]
    ldr     r0, =INTR_VBLANK
    ldr     r1, =HOOK_ENTRY
    str     r1, [r0]

    @ スクリプトの続きを waitstate へ進める（このコードの中身を命令として読ませない）
    ldr     r0, =RESUME_OFF
    adds    r0, r6, r0
    str     r0, [r7, #8]            @ ctx->scriptPtr

    pop     {r4-r7}
    pop     {r0}
    bx      r0

call_r2:
    bx      r2

    .pool
