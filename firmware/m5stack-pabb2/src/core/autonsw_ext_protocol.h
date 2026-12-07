/*  autonsw_ext_protocol.h — AutoNSW 独自の拡張プロトコル（Phase 6 の最初の部分と Phase 14）
 *
 *  PABotBase2 には独自拡張用に予約された領域がない。PA を壊さないために次を守る。
 *  - 取り決め（EXT_HELLO）が済むまで、デバイスは拡張のメッセージを一切送らず、
 *    0xF0〜0xFE の要求には標準の REQUEST_DROPPED で答える。PA がこの範囲を使っても害がない。
 *  - PC（AutoNSW）は DEVICE_NAME が "AutoNSW-M5Stack-PABB2" で始まるときだけ EXT_HELLO を送る。
 *    公式ファームには拡張のメッセージを送らない。
 *  - 取り決めはセッションごと。ASK_RESET で無効に戻る。
 *  - 拡張の要求・応答は、標準のメッセージの枠（長さ・オペコード・ID）と標準の応答
 *    （RET_U32・RET_DATA）を使う。USB シリアルに枠のない文字列やログは混ぜない。
 *
 *  数値はすべてリトルエンディアン（ESP32・x86 と同じ。PABotBase2 の標準のメッセージと同じ）。
 */
#ifndef AutoNSW_ExtProtocol_H
#define AutoNSW_ExtProtocol_H

#include <stdint.h>
#include "Common/PABotBase2/PABotBase2_MessageProtocol.h"

#pragma pack(push, 1)

namespace AutoNSW{
namespace Ext{

//  拡張プロトコルの版（PABotBase2 の版とは別）。上 8 桁が同じなら互換。
constexpr uint32_t PROTOCOL_VERSION = 2026120700;

//  EXT_HELLO の印（15 文字＋終端 = 16 バイト）
constexpr char MAGIC[16] = "AutoNSW-M5Ext-1";

constexpr uint8_t OPCODE_FIRST                  = 0xF0;
constexpr uint8_t OPCODE_LAST                   = 0xFE;

constexpr uint8_t OPCODE_HELLO                  = 0xF0;     //  → RET_DATA HelloResponse
constexpr uint8_t OPCODE_GET_DIAGNOSTICS        = 0xF1;     //  → RET_DATA ControllerDiagnosticsWire（対応しなければ空）
constexpr uint8_t OPCODE_KEEPALIVE_GET_STATUS   = 0xF4;     //  → RET_DATA KeepaliveStatusWire
constexpr uint8_t OPCODE_KEEPALIVE_GET_SETTINGS = 0xF5;     //  → RET_DATA KeepaliveSettingsWire
constexpr uint8_t OPCODE_KEEPALIVE_SET_SETTINGS = 0xF6;     //  KeepaliveSettingsWire → RET_U32 Result
constexpr uint8_t OPCODE_KEEPALIVE_SET_MODE     = 0xF7;     //  SetMode → RET_U32 Result
constexpr uint8_t OPCODE_KEEPALIVE_RNG_LOCK     = 0xF8;     //  RngLock → RET_U32 Result
constexpr uint8_t OPCODE_KEEPALIVE_AUTO_PERMIT  = 0xF9;     //  AutoPermit → RET_U32 Result

constexpr uint32_t CAP_KEEPALIVE                = 1u << 0;
constexpr uint32_t CAP_DIAGNOSTICS              = 1u << 1;

enum Result : uint32_t{
    RESULT_OK                   = 0,
    RESULT_NEEDS_USER_EXPLICIT  = 1,    //  ALWAYS は利用者が明示的に選んだときだけ
    RESULT_RNG_LOCKED           = 2,    //  RNG_LOCK 中はモードを変えられない（先に解除）
    RESULT_INVALID              = 3,
    RESULT_CLAMPED              = 4,    //  範囲外の値を直して入れた
};

struct Hello : PokemonAutomation::PABotBase2::MessageHeader{
    char magic[16];
    uint32_t client_version;
};
struct HelloResponse{
    uint32_t ext_version;
    uint32_t capabilities;
};

struct KeepaliveSettingsWire{
    uint32_t interval_ms;
    uint16_t hold_ms;
    uint16_t tilt;
    uint8_t stick;                  //  0: 左、1: 右
    uint8_t direction;              //  0: 右、1: 左、2: 上、3: 下
    uint8_t input_allowed;
    uint8_t allow_during_safety_stop;
    uint32_t pc_idle_release_ms;
    uint32_t recent_input_guard_ms;
    uint32_t settle_ms;
    char profile[16];
};
static_assert(sizeof(KeepaliveSettingsWire) == 40, "wire size");

namespace StatusFlag{
    constexpr uint8_t ENABLED           = 1u << 0;
    constexpr uint8_t PULSE_ACTIVE      = 1u << 1;
    constexpr uint8_t AUTO_PERMITTED    = 1u << 2;
    constexpr uint8_t BT_CONNECTED      = 1u << 3;
    constexpr uint8_t EXTENSION_ACTIVE  = 1u << 4;
    constexpr uint8_t EMERGENCY_STOP    = 1u << 5;
}
struct KeepaliveStatusWire{
    uint8_t mode;
    uint8_t mode_before_lock;
    uint8_t flags;                  //  StatusFlag
    uint8_t reserved;
    uint32_t inhibit;               //  KeepaliveInhibit のビット
    uint32_t pulses;
    uint32_t pulses_aborted;
    int32_t ms_since_last_pulse;    //  -1: まだ出していない
    int32_t ms_since_last_activity;
    int32_t ms_until_next;          //  -1: 禁止中
    int32_t auto_permit_ms_left;    //  -1: 期限なし or 許可なし
};
static_assert(sizeof(KeepaliveStatusWire) == 32, "wire size");

//  Switch との接続の診断（実機の確かめ用）。64 バイト
namespace DiagFlag{
    constexpr uint8_t DISCOVERABLE      = 1u << 0;
    constexpr uint8_t PAIRED            = 1u << 1;
    constexpr uint8_t IMU_ENABLED       = 1u << 2;
    constexpr uint8_t VIBRATION_ENABLED = 1u << 3;
    constexpr uint8_t DEVICE_INFO       = 1u << 4;     //  Switch が機器情報を聞いた
}
struct ControllerDiagnosticsWire{
    uint8_t bt_state;               //  0 OFF、1 起動中、2 ペアリング待ち、3 再接続中、4 初期化中、5 操作可能、6 Switch の求めで切断中
    uint8_t player_lights;
    uint8_t input_mode;             //  0 未設定、0x30 標準、0x31 NFC/IR、0x3F 簡易
    uint8_t flags;                  //  DiagFlag
    uint32_t connects;
    uint32_t disconnects;
    uint32_t reconnect_attempts;
    uint32_t reconnect_failures;
    uint32_t input_reports;         //  送った 0x30
    uint32_t replies_sent;          //  送った 0x21
    uint32_t replies_dropped;       //  送る前に溢れた 0x21
    uint32_t subcommands;
    uint32_t unknown_subcommands;
    uint8_t last_unknown_subcommand;
    uint8_t last_disconnect_reason; //  HCI の切断の理由
    uint8_t last_connect_status;    //  最後のつなぎに行った結果（0 は成功）
    uint8_t reserved;
    uint32_t report_gap_max_us;     //  0x30 を送る間隔の最大（READY の間）
    uint32_t report_gaps_over_30ms; //  間隔が 30ms を超えた回数（READY の間）
    uint32_t uptime_ms;
    uint32_t free_heap;
    uint32_t min_free_heap;
};
static_assert(sizeof(ControllerDiagnosticsWire) == 64, "wire size");

struct SetMode : PokemonAutomation::PABotBase2::MessageHeader{
    uint8_t mode;
    uint8_t flags;                  //  bit0: 利用者が明示的に選んだ（ALWAYS に必要）
};
struct RngLock : PokemonAutomation::PABotBase2::MessageHeader{
    uint8_t action;                 //  1: ロック、0: 解除して元のモードへ、2: 解除して OFF
};
struct AutoPermit : PokemonAutomation::PABotBase2::MessageHeader{
    uint8_t permit;                 //  1: 許可、0: 取り消し
    uint32_t lease_ms;              //  0: 取り消すまで（セッションが切れても消える）
};

}
}

#pragma pack(pop)
#endif
