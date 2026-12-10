@ launcher — hexpad v2 への飛び台（SB2+0xC78 に置く、32 バイト）
@ 簡易版エディタの SELECT（入力位置 0000 から実行）や、フックから関数として呼ばれる。
@ gSaveBlock1Ptr（0x03004238、実機確認）から SB1+0x3624 を求め、v2 の先頭が push {r4-r7, lr}（F0 B5）なら
@ そこへ飛ぶ（戻り先 lr はそのまま。v2 が r0=0 で戻る）。違えば何もせず r0=0 で戻る（RamScript が消されたとき）。
    .syntax unified
    .thumb
    .text
    .global launch
launch:
    ldr r0, =0x03004238
    ldr r0, [r0]
    ldr r1, =0x3624
    adds r0, r0, r1
    ldrb r1, [r0, #1]
    cmp r1, #0xB5
    bne 1f
    adds r0, #1
    bx r0
1:  movs r0, #0
    bx lr
    .align 2
    .ltorg
