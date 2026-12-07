/*  ns1_pro_protocol.h — Switch（NS1）から見た「ワイヤレス Pro コントローラー」の振る舞い
 *
 *  Bluetooth の上の HID の中身（入力レポート 0x30・0x21、サブコマンドの応答、SPI フラッシュの模倣）だけを持つ。
 *  BTstack に依らないので、ホストで試験できる（tests/host/test_ns1_pro_protocol.cpp）。
 *  Bluetooth の接続・SDP・送る間隔の時計は esp32/main/bt_ns1_backend.cpp が受け持つ。
 *
 *  資料:
 *    - Brikwerk/nxbt（MIT License, Copyright (c) 2019 Reece Walsh）の nxbt/controller/protocol.py と
 *      sdp/switch-controller.xml。応答の値（ACK の値、機器情報、SPI の既定の中身、MCU 設定の応答）と
 *      HID 記述子はここから取った。詳しくは docs/仕様書.md の 5 章と third_party の記載。
 *    - dekuNukem/Nintendo_Switch_Reverse_Engineering（ライセンスの記載なし）は、仕様の理解にだけ使い、文章は写していない。
 *    - joycontrol（GPL-3.0）のコードは見ていない・写していない。
 *
 *  レポートの形（L2CAP の HID ヘッダー 0xA1/0xA2 を除いた、レポート ID からの並び）:
 *    入力 0x30: [0]=0x30 [1]=タイマー [2]=電池・接続 [3..5]=ボタン [6..8]=左スティック [9..11]=右スティック
 *               [12]=振動の状態 [13..48]=6 軸センサー（12 バイト×3）
 *    入力 0x21: [0..12] は 0x30 と同じ、[13]=ACK [14]=サブコマンドの ID [15..48]=応答のデータ
 *    出力 0x01: [0]=通し番号 [1..8]=振動 [9]=サブコマンドの ID [10..]=引数   （ID は別に渡す）
 *    出力 0x10: [0]=通し番号 [1..8]=振動（応答なし）
 */
#ifndef AutoNSW_Ns1ProProtocol_H
#define AutoNSW_Ns1ProProtocol_H

#include <stdint.h>
#include <stddef.h>
#include "Common/ControllerStates/NintendoSwitch_OemController_State.h"

namespace AutoNSW{
namespace Ns1Pro{

using PokemonAutomation::NintendoSwitch::OemController_State0x30;

//  レポート ID を含む長さ（L2CAP の 0xA1 を除く）
constexpr size_t INPUT_REPORT_SIZE = 49;

//  SDP に載せる HID 記述子（nxbt の switch-controller.xml、MIT）
extern const uint8_t HID_DESCRIPTOR[];
extern const size_t HID_DESCRIPTOR_SIZE;

constexpr uint16_t USB_VENDOR_ID    = 0x057E;   //  Nintendo（Device ID の SDP 記録用）
constexpr uint16_t USB_PRODUCT_ID   = 0x2009;   //  Pro Controller
constexpr uint32_t CLASS_OF_DEVICE  = 0x002508; //  周辺機器・ゲームパッド
constexpr const char* DEVICE_NAME   = "Pro Controller";

//  ---- 模倣する SPI フラッシュ ----
//  本物は 512KB。Switch と PA が使うのは工場出荷の値（0x6000〜0x6FFF）と利用者の補正値（0x8000〜0x8FFF）だけなので、
//  この 2 ページを持ち、ほかは 0xFF（消去済み）として読ませる。
class SpiFlash{
public:
    static constexpr uint32_t FACTORY_BASE  = 0x6000;
    static constexpr uint32_t USER_BASE     = 0x8000;
    static constexpr uint32_t PAGE_SIZE     = 0x1000;

    SpiFlash(){ reset_to_defaults(); }

    //  既定の中身（nxbt の値。スティックの補正は PA の 12 ビットの値に合わせる。docs/仕様書.md の 5.4）
    void reset_to_defaults();

    //  範囲外は 0xFF を返す（本物の消去済みの領域と同じ）。
    void read(uint32_t address, uint8_t bytes, uint8_t* out) const;
    //  2 ページの外への書き込みは false（何も変えない）。
    bool write(uint32_t address, uint8_t bytes, const uint8_t* data);
    //  Switch からの書き込みを受け付けるか（利用者の補正値のページだけ）
    static bool switch_may_write(uint32_t address, uint8_t bytes);

private:
    uint8_t* locate(uint32_t address);
    const uint8_t* locate(uint32_t address) const;

    uint8_t m_factory[PAGE_SIZE];
    uint8_t m_user[PAGE_SIZE];
};

enum class InputMode : uint8_t{
    NOT_SET     = 0,
    FULL        = 0x30,     //  標準（0x30 を一定の間隔で送る）
    NFC_IR      = 0x31,
    SIMPLE_HID  = 0x3F,
};

//  サブコマンド 0x06（HCI の状態）の要求。Switch がスリープするときなどに来る。
enum class HciRequest : uint8_t{
    NONE        = 0xff,
    DISCONNECT  = 0x00,     //  切断（Switch のスリープなど）
    RECONNECT   = 0x01,     //  再起動して再接続
    PAIR        = 0x02,
    HOME        = 0x04,
};

struct ProtocolCounters{
    uint32_t output_reports = 0;
    uint32_t subcommands = 0;
    uint32_t unknown_subcommands = 0;
    uint32_t malformed = 0;
    uint32_t input_reports = 0;
    uint8_t last_unknown_subcommand = 0;
};

class Controller{
public:
    explicit Controller(SpiFlash& spi);

    //  接続ごとに最初からやり直す（タイマー・入力モード・プレイヤーランプなど）。SPI と MAC は残す。
    void reset_session();
    //  自分の Bluetooth アドレス（機器情報の応答に入れる。表記の順＝上位バイトから）
    void set_mac(const uint8_t mac[6]);

    //  PC から来た入力の状態（ボタン・スティック・6 軸）。次のレポートから反映。
    void set_state(const OemController_State0x30& state){ m_state = state; }
    const OemController_State0x30& state() const{ return m_state; }

    //  Switch からの出力レポート（report_id と、その後ろのデータ）。
    //  応答（0x21）を作ったら reply に入れて、その長さ（INPUT_REPORT_SIZE）を返す。応答がなければ 0。
    size_t on_output_report(uint8_t report_id, const uint8_t* data, size_t size, uint32_t now_ms, uint8_t reply[INPUT_REPORT_SIZE]);

    //  一定の間隔で送る入力レポート（0x30）を作る。長さを返す。
    size_t build_input_report(uint32_t now_ms, uint8_t out[INPUT_REPORT_SIZE]);

    //  今の状態に合った送る間隔（ms）。
    //  Switch の最初の要求が来るまでは間をあけ、入力モードとプレイヤーランプが決まったら本来の間隔にする（nxbt と同じ考え方）。
    uint32_t report_interval_ms() const;
    static constexpr uint32_t INTERVAL_BEFORE_FIRST_REQUEST_MS  = 1000;
    static constexpr uint32_t INTERVAL_HANDSHAKE_MS             = 66;
    static constexpr uint32_t INTERVAL_READY_MS                 = 15;   //  公式 PABotBase2-ESP32 と同じ 15ms

    //  ---- 状態（LCD・PA の REQUEST_STATUS 用） ----
    bool got_first_request() const{ return m_got_first_request; }
    bool device_info_queried() const{ return m_device_info_queried; }
    InputMode input_mode() const{ return m_mode; }
    uint8_t player_lights() const{ return m_player_lights; }
    bool imu_enabled() const{ return m_imu_enabled; }
    bool vibration_enabled() const{ return m_vibration_enabled; }
    //  Switch が入力を受け付ける状態か（入力モードが 0x30 で、プレイヤーランプが点いた）
    bool ready() const{ return m_mode == InputMode::FULL && m_player_lights != 0; }

    //  サブコマンド 0x06 の要求を取り出す（一度だけ返す）
    HciRequest take_hci_request();

    const ProtocolCounters& counters() const{ return m_counters; }

private:
    void fill_standard(uint8_t report_id, uint32_t now_ms, uint8_t out[INPUT_REPORT_SIZE]);
    void fill_inputs(uint8_t out[INPUT_REPORT_SIZE]) const;
    uint8_t next_timer(uint32_t now_ms);
    void handle_subcommand(uint8_t id, const uint8_t* args, size_t args_size, uint8_t reply[INPUT_REPORT_SIZE]);

    SpiFlash& m_spi;
    uint8_t m_mac[6] = {};
    OemController_State0x30 m_state;

    bool m_got_first_request = false;
    bool m_device_info_queried = false;
    InputMode m_mode = InputMode::NOT_SET;
    uint8_t m_player_lights = 0;
    bool m_imu_enabled = false;
    bool m_vibration_enabled = false;
    HciRequest m_hci_request = HciRequest::NONE;

    bool m_timer_started = false;
    uint32_t m_timer_last_ms = 0;
    uint32_t m_timer_fraction = 0;  //  タイマーの端数（1/1000 刻み）
    uint8_t m_timer = 0;
    uint8_t m_vibrator_index = 0;

    ProtocolCounters m_counters;
};

}
}
#endif
