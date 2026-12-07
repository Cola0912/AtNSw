/*  PABotBase2_Config.h — AutoNSW 独自の設定（PABB2_SIZING_OVERRIDE で読まれる）
 *
 *  公式 PABotBase2-ESP32 (fw 2026101400) が PA に返した値（作業記録.md, 2026-12-05 の
 *  SerialPrograms.log）に合わせる: 受信パケットの最大 64 バイト、並べ替えの窓 128。
 *  バッファの大きさは ESP32 の RAM（約 320KB）を考えて決める。
 */
#ifndef AutoNSW_PABotBase2_Config_H
#define AutoNSW_PABotBase2_Config_H

#define PABB2_MAX_INCOMING_PACKET_SIZE          ((uint16_t)64)

#define PABB2_PacketSender_SLOT_CAPACITY        128     //  2 の累乗、最大 128
#define PABB2_PacketSender_BUFFER_SIZE          8192
#define PABB2_PacketSender_RETRANSMIT_COUNTER   2

#define PABB2_StreamCoalescer_SLOT_CAPACITY     128
#define PABB2_StreamCoalescer_BUFFER_SIZE       8192

#endif
