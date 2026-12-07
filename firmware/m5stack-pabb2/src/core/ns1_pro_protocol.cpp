/*  ns1_pro_protocol.cpp — 説明は ns1_pro_protocol.h を参照
 *
 *  応答の値・SPI の既定の中身・HID 記述子は Brikwerk/nxbt による:
 *
 *    MIT License
 *    Copyright (c) 2019 Reece Walsh
 *
 *    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
 *    associated documentation files (the "Software"), to deal in the Software without restriction, including
 *    without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *    copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the
 *    following conditions:
 *
 *    The above copyright notice and this permission notice shall be included in all copies or substantial
 *    portions of the Software.
 *
 *    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT
 *    LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO
 *    EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
 *    IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR
 *    THE USE OR OTHER DEALINGS IN THE SOFTWARE.
 */

#include <string.h>
#include "ns1_pro_protocol.h"

namespace AutoNSW{
namespace Ns1Pro{

using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;

//  nxbt/controller/sdp/switch-controller.xml の HIDDescriptorList（170 バイト）
//    入力 0x21・0x30: 48 バイト、0x31〜0x33: 361 バイト、0x3F: 簡易 HID
//    出力 0x01・0x10・0x11・0x12: 48 バイト
const uint8_t HID_DESCRIPTOR[] = {
    0x05, 0x01, 0x09, 0x05, 0xa1, 0x01, 0x06, 0x01, 0xff, 0x85, 0x21, 0x09, 0x21, 0x75, 0x08, 0x95,
    0x30, 0x81, 0x02, 0x85, 0x30, 0x09, 0x30, 0x75, 0x08, 0x95, 0x30, 0x81, 0x02, 0x85, 0x31, 0x09,
    0x31, 0x75, 0x08, 0x96, 0x69, 0x01, 0x81, 0x02, 0x85, 0x32, 0x09, 0x32, 0x75, 0x08, 0x96, 0x69,
    0x01, 0x81, 0x02, 0x85, 0x33, 0x09, 0x33, 0x75, 0x08, 0x96, 0x69, 0x01, 0x81, 0x02, 0x85, 0x3f,
    0x05, 0x09, 0x19, 0x01, 0x29, 0x10, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x10, 0x81, 0x02,
    0x05, 0x01, 0x09, 0x39, 0x15, 0x00, 0x25, 0x07, 0x75, 0x04, 0x95, 0x01, 0x81, 0x42, 0x05, 0x09,
    0x75, 0x04, 0x95, 0x01, 0x81, 0x01, 0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x33, 0x09, 0x34,
    0x16, 0x00, 0x00, 0x27, 0xff, 0xff, 0x00, 0x00, 0x75, 0x10, 0x95, 0x04, 0x81, 0x02, 0x06, 0x01,
    0xff, 0x85, 0x01, 0x09, 0x01, 0x75, 0x08, 0x95, 0x30, 0x91, 0x02, 0x85, 0x10, 0x09, 0x10, 0x75,
    0x08, 0x95, 0x30, 0x91, 0x02, 0x85, 0x11, 0x09, 0x11, 0x75, 0x08, 0x95, 0x30, 0x91, 0x02, 0x85,
    0x12, 0x09, 0x12, 0x75, 0x08, 0x95, 0x30, 0x91, 0x02, 0xc0,
};
const size_t HID_DESCRIPTOR_SIZE = sizeof(HID_DESCRIPTOR);


//  ============================================================ SPI フラッシュ

namespace{

//  12 ビットの 2 つの値を 3 バイトに詰める（スティックの補正値・入力レポートと同じ形）
void pack12(uint8_t out[3], uint16_t x, uint16_t y){
    out[0] = (uint8_t)(x & 0xff);
    out[1] = (uint8_t)(((x >> 8) & 0x0f) | ((y & 0x0f) << 4));
    out[2] = (uint8_t)((y >> 4) & 0xff);
}

//  スティックの補正値。PA は中立を 0x800、端を 0x000・0xFFF とする 12 ビットの値を送り、
//  「本体の補正で端に届く手前で振り切れる」「少し倒すと遊びを越える」ことを見込んで値を作る
//  （PA の JoystickTools の Pro コントローラーの閾値 1874 / 320、2048 を全体とする）。
//  それに合わせ、中心 0x800、中心からの幅 2048-320 = 1728（0x6C0）、遊び 2048-1874 = 174（0xAE）とする。
//  公式ファームの値は分からないので推定。実機で倒し量と本体の反応を確かめる（docs/仕様書.md の 5.4）。
constexpr uint16_t STICK_CENTER = 0x800;
constexpr uint16_t STICK_RANGE  = 0x6C0;
constexpr uint16_t STICK_DEADZONE = 0x0AE;

}

void SpiFlash::reset_to_defaults(){
    memset(m_factory, 0xff, sizeof(m_factory));
    memset(m_user, 0xff, sizeof(m_user));

    //  0x6000〜0x600F: シリアル番号。0xFF は「なし」（nxbt）

    //  0x6020: 6 軸センサーの工場出荷の補正値（nxbt）
    static const uint8_t IMU_CAL[24] = {
        0xD3, 0xFF, 0xD5, 0xFF, 0x55, 0x01,     //  加速度の原点
        0x00, 0x40, 0x00, 0x40, 0x00, 0x40,     //  加速度の感度
        0x19, 0x00, 0xDD, 0xFF, 0xDC, 0xFF,     //  静止時のジャイロの原点
        0x3B, 0x34, 0x3B, 0x34, 0x3B, 0x34,     //  ジャイロの感度
    };
    memcpy(m_factory + 0x020, IMU_CAL, sizeof(IMU_CAL));

    //  0x603D: 左スティック（中心より上の幅、中心、中心より下の幅）
    pack12(m_factory + 0x03D, STICK_RANGE, STICK_RANGE);
    pack12(m_factory + 0x040, STICK_CENTER, STICK_CENTER);
    pack12(m_factory + 0x043, STICK_RANGE, STICK_RANGE);
    //  0x6046: 右スティック（中心、中心より下の幅、中心より上の幅）
    pack12(m_factory + 0x046, STICK_CENTER, STICK_CENTER);
    pack12(m_factory + 0x049, STICK_RANGE, STICK_RANGE);
    pack12(m_factory + 0x04C, STICK_RANGE, STICK_RANGE);
    //  0x604F: 0xFF（区切り）

    //  0x6050: 本体の色・ボタンの色（PA の 0x92 で書き換えられる）。グリップの色 0x6056〜は 0xFF（nxbt と同じ）
    static const uint8_t COLORS[6] = {0x32, 0x32, 0x32, 0xFF, 0xFF, 0xFF};
    memcpy(m_factory + 0x050, COLORS, sizeof(COLORS));

    //  0x6080: 6 軸センサーの水平の補正（Pro コントローラー、nxbt）
    static const uint8_t SENSOR_PARAMS[6] = {0x50, 0xFD, 0x00, 0x00, 0xC6, 0x0F};
    memcpy(m_factory + 0x080, SENSOR_PARAMS, sizeof(SENSOR_PARAMS));

    //  0x6086・0x6098: スティックの設定 1・2（nxbt の値。遊びだけ上の推定値に合わせる）
    uint8_t stick_params[18] = {
        0x0F, 0x30, 0x61,
        0x00, 0x00, 0x00,                       //  遊び（12 ビット）と範囲の比（12 ビット、0xF33）
        0xD4, 0x14, 0x54,
        0x41, 0x15, 0x54,
        0xC7, 0x79, 0x9C,
        0x33, 0x36, 0x63,
    };
    pack12(stick_params + 3, STICK_DEADZONE, 0xF33);
    memcpy(m_factory + 0x086, stick_params, sizeof(stick_params));
    memcpy(m_factory + 0x098, stick_params, sizeof(stick_params));

    //  0x8010〜: 利用者の補正値。0xFF は「なし」
}

uint8_t* SpiFlash::locate(uint32_t address){
    if (address >= FACTORY_BASE && address < FACTORY_BASE + PAGE_SIZE){
        return m_factory + (address - FACTORY_BASE);
    }
    if (address >= USER_BASE && address < USER_BASE + PAGE_SIZE){
        return m_user + (address - USER_BASE);
    }
    return nullptr;
}
const uint8_t* SpiFlash::locate(uint32_t address) const{
    return const_cast<SpiFlash*>(this)->locate(address);
}

void SpiFlash::read(uint32_t address, uint8_t bytes, uint8_t* out) const{
    for (uint8_t i = 0; i < bytes; i++){
        const uint8_t* p = locate(address + i);
        out[i] = p ? *p : 0xff;
    }
}

bool SpiFlash::write(uint32_t address, uint8_t bytes, const uint8_t* data){
    for (uint8_t i = 0; i < bytes; i++){
        if (locate(address + i) == nullptr){
            return false;
        }
    }
    for (uint8_t i = 0; i < bytes; i++){
        *locate(address + i) = data[i];
    }
    return true;
}

bool SpiFlash::switch_may_write(uint32_t address, uint8_t bytes){
    return address >= USER_BASE && (uint64_t)address + bytes <= (uint64_t)USER_BASE + PAGE_SIZE;
}


//  ============================================================ コントローラー

namespace{

//  サブコマンドの ID
constexpr uint8_t SUB_PAIRING           = 0x01;
constexpr uint8_t SUB_DEVICE_INFO       = 0x02;
constexpr uint8_t SUB_SET_INPUT_MODE    = 0x03;
constexpr uint8_t SUB_TRIGGER_ELAPSED   = 0x04;
constexpr uint8_t SUB_SET_HCI_STATE     = 0x06;
constexpr uint8_t SUB_SHIPMENT          = 0x08;
constexpr uint8_t SUB_SPI_READ          = 0x10;
constexpr uint8_t SUB_SPI_WRITE         = 0x11;
constexpr uint8_t SUB_SPI_ERASE         = 0x12;
constexpr uint8_t SUB_MCU_CONFIG        = 0x21;
constexpr uint8_t SUB_MCU_STATE         = 0x22;
constexpr uint8_t SUB_SET_PLAYER_LIGHTS = 0x30;
constexpr uint8_t SUB_GET_PLAYER_LIGHTS = 0x31;
constexpr uint8_t SUB_HOME_LIGHT        = 0x38;
constexpr uint8_t SUB_IMU_ENABLE        = 0x40;
constexpr uint8_t SUB_IMU_SENSITIVITY   = 0x41;
constexpr uint8_t SUB_VIBRATION_ENABLE  = 0x48;

//  サブコマンドの応答の SPI 読み出しで返せる最大（49 - 20）
constexpr uint8_t SPI_READ_MAX = 29;

//  電池（満充電・充電中 0x9）と接続（Pro コントローラー 0x0）（nxbt）
constexpr uint8_t BATTERY_CONNECTION = 0x90;

//  振動の状態のバイト。サブコマンドに答えるたびに替える（nxbt は 4 つから無作為に選ぶ。ここでは順に回す）
constexpr uint8_t VIBRATOR_BYTES[4] = {0xA0, 0xB0, 0xC0, 0x90};

}

Controller::Controller(SpiFlash& spi)
    : m_spi(spi)
    , m_state(OemController_State0x30_NEUTRAL_STATE)
{}

void Controller::reset_session(){
    m_got_first_request = false;
    m_device_info_queried = false;
    m_mode = InputMode::NOT_SET;
    m_player_lights = 0;
    m_imu_enabled = false;
    m_vibration_enabled = false;
    m_hci_request = HciRequest::NONE;
    m_timer_started = false;
    m_timer_fraction = 0;
    m_timer = 0;
    m_vibrator_index = 0;
}

void Controller::set_mac(const uint8_t mac[6]){
    memcpy(m_mac, mac, 6);
}

HciRequest Controller::take_hci_request(){
    HciRequest r = m_hci_request;
    m_hci_request = HciRequest::NONE;
    return r;
}

uint32_t Controller::report_interval_ms() const{
    if (!m_got_first_request){
        return INTERVAL_BEFORE_FIRST_REQUEST_MS;
    }
    if (!ready()){
        return INTERVAL_HANDSHAKE_MS;
    }
    return INTERVAL_READY_MS;
}

uint8_t Controller::next_timer(uint32_t now_ms){
    //  本物は約 5ms ごとに 1 進む（Switch は遅延の見積もりに使う）
    if (!m_timer_started){
        m_timer_started = true;
        m_timer_last_ms = now_ms;
        m_timer = 0;
        return m_timer;
    }
    uint32_t elapsed = now_ms - m_timer_last_ms;
    m_timer_last_ms = now_ms;
    m_timer_fraction += elapsed * 1000;
    m_timer = (uint8_t)(m_timer + m_timer_fraction / 5000);
    m_timer_fraction %= 5000;
    return m_timer;
}

void Controller::fill_standard(uint8_t report_id, uint32_t now_ms, uint8_t out[INPUT_REPORT_SIZE]){
    memset(out, 0, INPUT_REPORT_SIZE);
    out[0] = report_id;
    out[1] = next_timer(now_ms);
    //  機器情報を聞かれるまでは、ボタンとスティックを入れない（nxbt と同じ）
    if (m_device_info_queried){
        fill_inputs(out);
    }
}

void Controller::fill_inputs(uint8_t out[INPUT_REPORT_SIZE]) const{
    const auto& b = m_state.buttons;
    out[2] = BATTERY_CONNECTION;
    out[3] = b.button3;
    out[4] = b.button4;
    out[5] = b.button5;
    memcpy(out + 6, b.left_joystick, 3);
    memcpy(out + 9, b.right_joystick, 3);
    out[12] = VIBRATOR_BYTES[m_vibrator_index];
}

size_t Controller::build_input_report(uint32_t now_ms, uint8_t out[INPUT_REPORT_SIZE]){
    fill_standard(0x30, now_ms, out);
    if (m_device_info_queried && m_imu_enabled){
        static_assert(sizeof(m_state.gyro) == 36, "6 軸の 3 回分は 36 バイト");
        memcpy(out + 13, &m_state.gyro, 36);
    }
    m_counters.input_reports++;
    return INPUT_REPORT_SIZE;
}

size_t Controller::on_output_report(
    uint8_t report_id, const uint8_t* data, size_t size, uint32_t now_ms, uint8_t reply[INPUT_REPORT_SIZE]
){
    m_counters.output_reports++;
    m_got_first_request = true;
    switch (report_id){
    case 0x01:
        //  [0]=通し番号 [1..8]=振動 [9]=サブコマンド [10..]=引数
        if (size < 10){
            m_counters.malformed++;
            return 0;
        }
        m_counters.subcommands++;
        m_vibrator_index = (uint8_t)((m_vibrator_index + 1) % 4);
        fill_standard(0x21, now_ms, reply);
        handle_subcommand(data[9], data + 10, size - 10, reply);
        return INPUT_REPORT_SIZE;
    case 0x10:
        //  振動だけ。応答しない（振動は模倣しない）
        return 0;
    default:
        //  0x11（NFC・IR の MCU）などは扱わない
        return 0;
    }
}

void Controller::handle_subcommand(uint8_t id, const uint8_t* args, size_t args_size, uint8_t reply[INPUT_REPORT_SIZE]){
    uint8_t& ack = reply[13];
    reply[14] = id;
    uint8_t* out = reply + 15;      //  応答のデータ（34 バイト）
    auto arg = [&](size_t i) -> uint8_t{ return i < args_size ? args[i] : 0; };
    auto arg_u32 = [&](size_t i) -> uint32_t{
        return (uint32_t)arg(i) | ((uint32_t)arg(i + 1) << 8) | ((uint32_t)arg(i + 2) << 16) | ((uint32_t)arg(i + 3) << 24);
    };

    switch (id){
    case SUB_DEVICE_INFO:
        //  ファームの版 3.8B、種類 0x03（Pro）、0x02、MAC、0x01、色は SPI から読む 0x01（nxbt）
        m_device_info_queried = true;
        fill_inputs(reply);         //  この応答から、ボタン・スティックを入れる
        ack = 0x82;
        out[0] = 0x03;
        out[1] = 0x8B;
        out[2] = 0x03;
        out[3] = 0x02;
        memcpy(out + 4, m_mac, 6);
        out[10] = 0x01;
        out[11] = 0x01;
        return;

    case SUB_SET_INPUT_MODE:
        ack = 0x80;
        switch (arg(0)){
        case 0x30: m_mode = InputMode::FULL; break;
        case 0x31: m_mode = InputMode::NFC_IR; break;
        case 0x3F: m_mode = InputMode::SIMPLE_HID; break;
        default: break;
        }
        return;

    case SUB_TRIGGER_ELAPSED:
        ack = 0x83;
        return;

    case SUB_SET_HCI_STATE:
        ack = 0x80;
        m_hci_request = (HciRequest)arg(0);
        return;

    case SUB_SHIPMENT:
        ack = 0x80;
        return;

    case SUB_SPI_READ:{
        uint32_t address = arg_u32(0);
        uint8_t length = arg(4);
        if (length > SPI_READ_MAX){
            length = SPI_READ_MAX;
        }
        ack = 0x90;
        out[0] = (uint8_t)address;
        out[1] = (uint8_t)(address >> 8);
        out[2] = (uint8_t)(address >> 16);
        out[3] = (uint8_t)(address >> 24);
        out[4] = length;
        m_spi.read(address, length, out + 5);
        return;
    }

    case SUB_SPI_WRITE:{
        //  利用者の補正値（0x8000〜）だけ受け付ける。工場出荷の値は書き換えさせない。
        uint32_t address = arg_u32(0);
        uint8_t length = arg(4);
        ack = 0x80;
        bool ok = args_size >= 5u + length
            && SpiFlash::switch_may_write(address, length)
            && m_spi.write(address, length, args + 5);
        out[0] = ok ? 0x00 : 0x01;     //  0x01: 書き込み禁止
        return;
    }

    case SUB_SPI_ERASE:{
        uint32_t address = arg_u32(0);
        ack = 0x80;
        bool ok = (address & ~0xfffu) == SpiFlash::USER_BASE;   //  利用者の補正値のページだけ消せる
        if (ok){
            uint8_t ff[16];
            memset(ff, 0xff, sizeof(ff));
            for (uint32_t a = SpiFlash::USER_BASE; a < SpiFlash::USER_BASE + SpiFlash::PAGE_SIZE; a += sizeof(ff)){
                m_spi.write(a, sizeof(ff), ff);
            }
        }
        out[0] = ok ? 0x00 : 0x01;
        return;
    }

    case SUB_MCU_CONFIG:{
        //  NFC・IR の MCU の設定（nxbt の応答）
        static const uint8_t PARAMS[8] = {0x01, 0x00, 0xFF, 0x00, 0x08, 0x00, 0x1B, 0x01};
        ack = 0xA0;
        memcpy(out, PARAMS, sizeof(PARAMS));
        reply[48] = 0xC8;
        return;
    }

    case SUB_SET_PLAYER_LIGHTS:
        ack = 0x80;
        m_player_lights = arg(0);
        return;

    case SUB_GET_PLAYER_LIGHTS:
        ack = 0xB0;
        out[0] = m_player_lights;
        return;

    case SUB_IMU_ENABLE:
        ack = 0x80;
        m_imu_enabled = arg(0) == 0x01;
        return;

    case SUB_VIBRATION_ENABLE:
        ack = 0x82;     //  nxbt
        m_vibration_enabled = true;
        return;

    case SUB_MCU_STATE:
    case SUB_HOME_LIGHT:
    case SUB_IMU_SENSITIVITY:
        ack = 0x80;
        return;

    case SUB_PAIRING:
    default:
        //  知らないサブコマンドにも ACK だけ返す（NACK を返すと Switch が同じ要求を繰り返すことがある）。
        //  何が来たかは数と最後の ID を診断に残す。
        ack = 0x80;
        m_counters.unknown_subcommands++;
        m_counters.last_unknown_subcommand = id;
        return;
    }
}

}
}
