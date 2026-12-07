/*  test_ns1_pro_protocol.cpp — Pro コントローラーの振る舞い（ns1_pro_protocol）の単体試験
 *
 *  Switch が送る出力レポートを手で作って渡し、応答の形と値を確かめる。
 *  BTSTACK_HID_PARSER が定義されていれば、BTstack の HID 記述子の解析で、記述子とレポートの長さが合うことも確かめる。
 */
#include <stdio.h>
#include <string.h>
#include <vector>
#include "ns1_pro_protocol.h"
#ifdef BTSTACK_HID_PARSER
extern "C"{
#include "btstack_hid_parser.h"
}
#endif

using namespace AutoNSW;
using namespace AutoNSW::Ns1Pro;
using PokemonAutomation::NintendoSwitch::OemController_State0x30;
using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;

static int failures = 0;
#define CHECK(cond) do{ if (!(cond)){ printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); failures++; } }while(0)

static uint8_t g_counter = 0;

//  サブコマンドの出力レポート 0x01（ID を除いた中身）を作って渡す
static size_t subcommand(Controller& c, uint8_t id, std::vector<uint8_t> args, uint32_t now, uint8_t reply[INPUT_REPORT_SIZE]){
    std::vector<uint8_t> data(48, 0);
    data[0] = g_counter++ & 0x0f;
    const uint8_t rumble[8] = {0x00, 0x01, 0x40, 0x40, 0x00, 0x01, 0x40, 0x40};
    memcpy(&data[1], rumble, 8);
    data[9] = id;
    for (size_t i = 0; i < args.size() && 10 + i < data.size(); i++){
        data[10 + i] = args[i];
    }
    return c.on_output_report(0x01, data.data(), data.size(), now, reply);
}
static size_t spi_read(Controller& c, uint32_t address, uint8_t length, uint32_t now, uint8_t reply[INPUT_REPORT_SIZE]){
    return subcommand(c, 0x10, {
        (uint8_t)address, (uint8_t)(address >> 8), (uint8_t)(address >> 16), (uint8_t)(address >> 24), length
    }, now, reply);
}
static void unpack12(const uint8_t* p, uint16_t& x, uint16_t& y){
    x = (uint16_t)(p[0] | ((p[1] & 0x0f) << 8));
    y = (uint16_t)((p[1] >> 4) | (p[2] << 4));
}

int main(){
    SpiFlash spi;
    Controller c(spi);
    const uint8_t MAC[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    c.set_mac(MAC);
    uint8_t r[INPUT_REPORT_SIZE];

    //  ---- HID 記述子 ----
    CHECK(HID_DESCRIPTOR_SIZE == 170);
    CHECK(HID_DESCRIPTOR[0] == 0x05 && HID_DESCRIPTOR[HID_DESCRIPTOR_SIZE - 1] == 0xc0);
#ifdef BTSTACK_HID_PARSER
    CHECK(btstack_hid_get_report_size_for_id(0x30, HID_REPORT_TYPE_INPUT, HID_DESCRIPTOR, HID_DESCRIPTOR_SIZE) == (int)INPUT_REPORT_SIZE - 1);
    CHECK(btstack_hid_get_report_size_for_id(0x21, HID_REPORT_TYPE_INPUT, HID_DESCRIPTOR, HID_DESCRIPTOR_SIZE) == (int)INPUT_REPORT_SIZE - 1);
    CHECK(btstack_hid_get_report_size_for_id(0x01, HID_REPORT_TYPE_OUTPUT, HID_DESCRIPTOR, HID_DESCRIPTOR_SIZE) == 48);
    CHECK(btstack_hid_get_report_size_for_id(0x10, HID_REPORT_TYPE_OUTPUT, HID_DESCRIPTOR, HID_DESCRIPTOR_SIZE) == 48);
    printf("  (HID 記述子を BTstack で解析: 0x30/0x21 は 48 バイト、0x01/0x10 は 48 バイト)\n");
#endif

    //  ---- つないだ直後: 要求が来るまでは間をあけ、ボタンも入れない ----
    CHECK(c.report_interval_ms() == Controller::INTERVAL_BEFORE_FIRST_REQUEST_MS);
    OemController_State0x30 s = OemController_State0x30_NEUTRAL_STATE;
    s.buttons.button3 = 0x08;                       //  A
    c.set_state(s);
    CHECK(c.build_input_report(0, r) == INPUT_REPORT_SIZE);
    CHECK(r[0] == 0x30 && r[1] == 0x00);
    {
        bool zero = true;
        for (size_t i = 2; i < INPUT_REPORT_SIZE; i++) zero = zero && r[i] == 0;
        CHECK(zero);                                //  機器情報を聞かれるまでは中身なし
    }
    c.set_state(OemController_State0x30_NEUTRAL_STATE);

    //  ---- 機器情報 0x02 ----
    CHECK(subcommand(c, 0x02, {}, 15, r) == INPUT_REPORT_SIZE);
    CHECK(c.got_first_request() && c.device_info_queried());
    CHECK(c.report_interval_ms() == Controller::INTERVAL_HANDSHAKE_MS);
    CHECK(r[0] == 0x21);
    CHECK(r[2] == 0x90);                            //  電池満・Pro
    CHECK(r[6] == 0x00 && r[7] == 0x08 && r[8] == 0x80);    //  左スティック中立（0x800, 0x800）
    CHECK(r[9] == 0x00 && r[10] == 0x08 && r[11] == 0x80);
    CHECK(r[13] == 0x82 && r[14] == 0x02);
    const uint8_t expect_info[12] = {0x03, 0x8B, 0x03, 0x02, 0x02, 0x11, 0x22, 0x33, 0x44, 0x55, 0x01, 0x01};
    CHECK(memcmp(r + 15, expect_info, 12) == 0);

    //  ---- SPI の読み出し ----
    //  シリアル番号: なし（0xFF）
    spi_read(c, 0x6000, 0x10, 30, r);
    CHECK(r[13] == 0x90 && r[14] == 0x10);
    CHECK(r[15] == 0x00 && r[16] == 0x60 && r[17] == 0 && r[18] == 0 && r[19] == 0x10);
    {
        bool ff = true;
        for (int i = 0; i < 16; i++) ff = ff && r[20 + i] == 0xff;
        CHECK(ff);
    }
    //  色（本体・ボタン・グリップ）
    spi_read(c, 0x6050, 0x0D, 45, r);
    const uint8_t expect_colors[13] = {0x32, 0x32, 0x32, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
    CHECK(memcmp(r + 20, expect_colors, 13) == 0);
    //  スティックの工場出荷の補正（左 9・右 9・区切り・色）。中心は PA の中立と同じ 0x800
    spi_read(c, 0x603D, 0x19, 60, r);
    {
        uint16_t x, y;
        unpack12(r + 20 + 3, x, y); CHECK(x == 0x800 && y == 0x800);      //  左の中心
        unpack12(r + 20 + 0, x, y); CHECK(x == 0x6C0 && y == 0x6C0);      //  左の上の幅
        unpack12(r + 20 + 6, x, y); CHECK(x == 0x6C0 && y == 0x6C0);      //  左の下の幅
        unpack12(r + 20 + 9, x, y); CHECK(x == 0x800 && y == 0x800);      //  右の中心
        CHECK(r[20 + 18] == 0xFF);
        CHECK(r[20 + 19] == 0x32 && r[20 + 22] == 0xFF);                  //  本体・ボタンの色
        //  PA の中立の 3 バイトは補正の中心と同じ並び
        CHECK(memcmp(r + 20 + 3, OemController_State0x30_NEUTRAL_STATE.buttons.left_joystick, 3) == 0);
    }
    //  6 軸の補正（nxbt の値）
    spi_read(c, 0x6020, 0x18, 75, r);
    CHECK(r[20] == 0xD3 && r[21] == 0xFF && r[26] == 0x00 && r[27] == 0x40 && r[43] == 0x34);
    //  センサーとスティックの設定 1（遊び 0xAE）
    spi_read(c, 0x6080, 0x18, 90, r);
    {
        const uint8_t head[6] = {0x50, 0xFD, 0x00, 0x00, 0xC6, 0x0F};
        CHECK(memcmp(r + 20, head, 6) == 0);
        uint16_t dz, ratio;
        unpack12(r + 20 + 6 + 3, dz, ratio);
        CHECK(dz == 0x0AE && ratio == 0xF33);
        CHECK(r[20 + 6] == 0x0F && r[20 + 6 + 17] == 0x63);
    }
    spi_read(c, 0x6098, 0x12, 105, r);
    CHECK(r[20] == 0x0F && r[20 + 3] == 0xAE);
    //  利用者の補正: なし
    spi_read(c, 0x8010, 0x18, 120, r);
    CHECK(r[20] == 0xFF && r[20 + 23] == 0xFF);
    //  長すぎる読み出しは 29 バイトに切る
    spi_read(c, 0x6000, 0x40, 135, r);
    CHECK(r[19] == 29);
    //  2 ページの外は 0xFF
    spi_read(c, 0x0000, 4, 150, r);
    CHECK(r[20] == 0xFF && r[23] == 0xFF);

    //  ---- 入力モード・プレイヤーランプ → 準備完了 ----
    CHECK(!c.ready());
    subcommand(c, 0x03, {0x30}, 165, r);
    CHECK(r[13] == 0x80 && r[14] == 0x03 && c.input_mode() == InputMode::FULL);
    subcommand(c, 0x48, {0x01}, 180, r);
    CHECK(r[13] == 0x82 && c.vibration_enabled());
    subcommand(c, 0x30, {0x01}, 195, r);
    CHECK(r[13] == 0x80 && r[14] == 0x30 && c.player_lights() == 0x01);
    CHECK(c.ready());
    CHECK(c.report_interval_ms() == Controller::INTERVAL_READY_MS);
    subcommand(c, 0x31, {}, 210, r);
    CHECK(r[13] == 0xB0 && r[15] == 0x01);
    subcommand(c, 0x04, {}, 225, r);
    CHECK(r[13] == 0x83);
    subcommand(c, 0x21, {0x21, 0x00, 0x00}, 240, r);
    CHECK(r[13] == 0xA0 && r[15] == 0x01 && r[22] == 0x01 && r[48] == 0xC8);

    //  ---- 入力レポートに PC の状態が入る ----
    s = OemController_State0x30_NEUTRAL_STATE;
    s.buttons.button3 = 0x08;                       //  A
    s.buttons.right_joystick[0] = 0x66; s.buttons.right_joystick[1] = 0x0a; s.buttons.right_joystick[2] = 0x80;
    s.gyro.time0.accel_z = 0x1000;
    c.set_state(s);
    c.build_input_report(255, r);
    CHECK(r[0] == 0x30 && r[2] == 0x90 && r[3] == 0x08);
    CHECK(r[9] == 0x66 && r[10] == 0x0a && r[11] == 0x80);
    CHECK(r[13] == 0 && r[17] == 0);                //  6 軸はまだ無効
    subcommand(c, 0x40, {0x01}, 270, r);
    CHECK(c.imu_enabled());
    c.build_input_report(285, r);
    CHECK(r[13 + 4] == 0x00 && r[13 + 5] == 0x10);  //  accel_z（リトルエンディアン）

    //  ---- タイマーは約 5ms ごとに 1 ----
    {
        c.build_input_report(300, r); uint8_t t0 = r[1];
        c.build_input_report(315, r); uint8_t t1 = r[1];
        c.build_input_report(330, r); uint8_t t2 = r[1];
        CHECK((uint8_t)(t1 - t0) == 3 && (uint8_t)(t2 - t1) == 3);
        c.build_input_report(338, r); uint8_t t3 = r[1];        //  8ms → 1（端数 3ms は持ち越す）
        c.build_input_report(345, r); uint8_t t4 = r[1];        //  3+7=10ms → 2
        CHECK((uint8_t)(t3 - t2) == 1 && (uint8_t)(t4 - t3) == 2);
    }

    //  ---- SPI の書き込み: 工場出荷の値は拒み、利用者の補正は受け付ける ----
    subcommand(c, 0x11, {0x50, 0x60, 0x00, 0x00, 0x03, 0x01, 0x02, 0x03}, 360, r);
    CHECK(r[13] == 0x80 && r[14] == 0x11 && r[15] == 0x01);
    spi_read(c, 0x6050, 3, 375, r);
    CHECK(r[20] == 0x32);
    subcommand(c, 0x11, {0x10, 0x80, 0x00, 0x00, 0x02, 0xB2, 0xA1}, 390, r);
    CHECK(r[15] == 0x00);
    spi_read(c, 0x8010, 2, 405, r);
    CHECK(r[20] == 0xB2 && r[21] == 0xA1);
    //  PA からの書き込み（SPI 0x92 と同じ経路）は工場出荷の色も書き換えられる
    const uint8_t pa_colors[3] = {0x1e, 0x0a, 0x0a};
    CHECK(spi.write(0x6050, 3, pa_colors));
    spi_read(c, 0x6050, 3, 420, r);
    CHECK(memcmp(r + 20, pa_colors, 3) == 0);
    CHECK(!spi.write(0x7000, 1, pa_colors));        //  2 ページの外

    //  ---- HCI の状態（Switch のスリープなど） ----
    subcommand(c, 0x06, {0x00}, 435, r);
    CHECK(r[13] == 0x80);
    CHECK(c.take_hci_request() == HciRequest::DISCONNECT);
    CHECK(c.take_hci_request() == HciRequest::NONE);

    //  ---- 知らないサブコマンド・壊れたレポート ----
    CHECK(subcommand(c, 0x5A, {}, 450, r) == INPUT_REPORT_SIZE);
    CHECK(r[13] == 0x80 && r[14] == 0x5A);
    CHECK(c.counters().unknown_subcommands == 1 && c.counters().last_unknown_subcommand == 0x5A);
    {
        uint8_t short_data[5] = {0};
        CHECK(c.on_output_report(0x01, short_data, sizeof(short_data), 465, r) == 0);
        CHECK(c.counters().malformed == 1);
        uint8_t rumble_only[48] = {0};
        CHECK(c.on_output_report(0x10, rumble_only, sizeof(rumble_only), 480, r) == 0);
    }

    //  ---- 振動の状態のバイトは応答ごとに替わる ----
    {
        subcommand(c, 0x38, {}, 495, r); uint8_t v0 = r[12];
        subcommand(c, 0x38, {}, 510, r); uint8_t v1 = r[12];
        CHECK(v0 != v1);
        CHECK(v0 == 0xA0 || v0 == 0xB0 || v0 == 0xC0 || v0 == 0x90);
    }

    //  ---- 接続し直したら最初から ----
    c.reset_session();
    CHECK(!c.got_first_request() && !c.device_info_queried() && !c.ready() && !c.imu_enabled());
    CHECK(c.player_lights() == 0 && c.input_mode() == InputMode::NOT_SET);
    CHECK(c.report_interval_ms() == Controller::INTERVAL_BEFORE_FIRST_REQUEST_MS);
    c.build_input_report(1000, r);
    CHECK(r[1] == 0 && r[3] == 0);
    spi_read(c, 0x8010, 2, 1015, r);
    CHECK(r[20] == 0xB2);                           //  SPI は残る

    if (failures == 0){
        printf("test_ns1_pro_protocol: OK\n");
        return 0;
    }
    printf("test_ns1_pro_protocol: %d failure(s)\n", failures);
    return 1;
}
