/*  main.cpp — ESP32 の入口
 *
 *  UART0 の上で PA の通信層・メッセージ層・コマンドキュー・スリープ防止を動かし、
 *  Bluetooth（BTstack）で Switch に NS1 のワイヤレス Pro コントローラーとしてつなぐ。
 *  ホストの模擬（tests/host/host_device_main.cpp）と同じ回し方をする。
 *
 *  タスク:
 *    pabb2_comm  コア 1・高い優先度。通信層の送受信と device.process()。
 *    btstack     コア 0。Bluetooth（bt_ns1_backend.cpp）。
 *    ui          コア 1・低い優先度。LCD とボタン（ui_task.cpp）。
 *  予定: 音。
 */
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "esp_system.h"
#include "esp_log.h"
#include "driver/gpio.h"

#include "Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.h"
#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
#include "bt_ns1_backend.h"
#include "buttons.h"
#include "ui_bridge.h"
#include "ui_task.h"
#include "pabb2_device.h"
#include "settings_store.h"
#include "uart_stream.h"

using namespace PokemonAutomation;
using namespace AutoNSW;

namespace{

//  ログは調査用の版（sdkconfig でログを有効にしたとき）だけ出る。通常の版では消える。
constexpr const char* TAG = "autonsw";

const DeviceIdentity IDENTITY{
    2026120700,                 //  AutoNSW 独自ファームの版（日付＋連番）
    PABB_PID_UNSPECIFIED,       //  公式の ESP32 の ID（0x10）を名乗らない
    "AutoNSW-M5Stack-PABB2",
};

UartStream g_uart;
BtNs1Backend* g_backend = nullptr;
UiBridge g_ui;

//  物理ボタン（入力専用のピン。基板側で引き上げ、押すと LOW）
const gpio_num_t BUTTON_PINS[3] = { GPIO_NUM_39, GPIO_NUM_38, GPIO_NUM_37 };    //  A・B・C

void setup_buttons(){
    gpio_config_t cfg = {};
    cfg.pin_bit_mask = (1ULL << 39) | (1ULL << 38) | (1ULL << 37);
    cfg.mode = GPIO_MODE_INPUT;
    cfg.pull_up_en = GPIO_PULLUP_DISABLE;       //  34〜39 には内部の引き上げがない
    cfg.pull_down_en = GPIO_PULLDOWN_DISABLE;
    cfg.intr_type = GPIO_INTR_DISABLE;
    gpio_config(&cfg);
}

//  ボタンを読み、C は押した瞬間に緊急停止する（UI の描画を待たない）。出来事は UI に渡す。
void poll_buttons(PABotBase2Device& device, WallClock now){
    static ButtonDebouncer buttons[3];
    uint32_t ms = (uint32_t)(esp_timer_get_time() / 1000);
    for (int k = 0; k < 3; k++){
        ButtonEvent e = buttons[k].update(gpio_get_level(BUTTON_PINS[k]) == 0, ms);
        if (e == ButtonEvent::NONE){
            continue;
        }
        static bool stopped_at_press[3] = {};
        if (e == ButtonEvent::PRESS){
            stopped_at_press[k] = device.command_queue().stopped();
            if (k == 2 && !stopped_at_press[k]){
                device.command_queue().emergency_stop("M5Stack button C", now);
                ESP_LOGI(TAG, "emergency stop (button C)");
            }
        }
        g_ui.push_event(UiButtonEvent{(PhysicalButton)k, e, stopped_at_press[k]});
    }
}

//  UI に渡す状態の写しを作る
void publish_snapshot(PABotBase2Device& device, WallClock now){
    UiSnapshot s;
    s.uptime_ms = (uint32_t)(esp_timer_get_time() / 1000);
    s.firmware_version = IDENTITY.firmware_version;
    s.controller_type = g_backend->controller_type();
    s.diag_valid = g_backend->diagnostics((uint8_t*)&s.diag, sizeof(s.diag)) == sizeof(s.diag);
    g_backend->controller_mac(s.local_mac);
    OemController_Status st = g_backend->status();
    memcpy(s.switch_addr, st.paired_mac_address, 6);

    const DeviceCounters& c = device.counters();
    s.messages_received = c.messages_received;
    s.messages_invalid = c.messages_invalid;
    if (c.messages_received > 0){
        s.ms_since_pc = std::chrono::duration_cast<std::chrono::milliseconds>(now - c.last_message_time).count();
    }
    s.extension_active = device.extension_active();

    const CommandQueue& q = device.command_queue();
    s.queue_size = (uint16_t)q.size();
    s.running = q.running();
    s.stopped = q.stopped();
    if (q.stopped() && q.stop_reason()){
        strncpy(s.stop_reason, q.stop_reason(), sizeof(s.stop_reason) - 1);
    }
    s.finished = q.finished_count();
    s.dropped = q.dropped_count();
    s.keepalive = device.keepalive().status(now);
    s.keepalive_interval_ms = device.keepalive().settings().interval_ms;
    g_ui.publish(s);
}

void comm_task(void*){
    //  通信層・メッセージ層は起動から終わりまで 1 つだけ（PC が開き直したら ASK_RESET で張り直す）。
    static PABotBase2::ReliableStreamConnectionFW connection(g_uart);
    static PABotBase2Device device(connection, *g_backend, IDENTITY);
    ESP_LOGI(TAG, "comm task started");
#if CONFIG_LOG_MAXIMUM_LEVEL >= 3
    int64_t next_log = esp_timer_get_time() + 3000000;
#endif
    int64_t next_snapshot = 0;
    while (true){
        connection.run_recv_events(milliseconds_to_duration(1));
        connection.run_send_events(milliseconds_to_duration(0));
        WallClock now = current_time();
        poll_buttons(device, now);
        if (g_ui.take_clear_stop_request() && device.command_queue().stopped()){
            device.command_queue().clear_stop();
            ESP_LOGI(TAG, "emergency stop cleared (LCD)");
        }
        KeepaliveRequest kr;
        if (g_ui.take_keepalive_request(kr)){
            Keepalive& k = device.keepalive();
            if (kr.set_interval){
                KeepaliveSettings ks = k.settings();
                ks.interval_ms = kr.interval_ms;
                k.set_settings(ks, now);
            }
            if (kr.set_mode){
                //  LCD の設定メニューは利用者の明示の操作（ALWAYS は確認の画面を経ている）。乱数調整のロック中は変わらない。
                k.set_mode(kr.mode, true, now);
            }
            ESP_LOGI(TAG, "keepalive request mode=%d interval=%u", kr.set_mode ? (int)kr.mode : -1, (unsigned)kr.interval_ms);
        }
        device.process(now);
        int64_t t = esp_timer_get_time();
        if (t >= next_snapshot){
            next_snapshot = t + 100000;
            publish_snapshot(device, now);
        }
#if CONFIG_LOG_MAXIMUM_LEVEL >= 3
        if (esp_timer_get_time() >= next_log){
            next_log += 3000000;
            ESP_LOGI(TAG, "alive rx=%u tx=%u bt_state=%u", (unsigned)g_uart.rx_total(), (unsigned)g_uart.tx_total(), (unsigned)g_backend->state());
        }
#endif
    }
}

}

extern "C" void app_main(void){
    static BtNs1Backend backend;
    g_backend = &backend;
    ESP_LOGI(TAG, "app_main");
    if (!g_uart.begin()){
        ESP_LOGE(TAG, "uart begin failed");
        esp_restart();
    }
    ESP_LOGI(TAG, "uart ok");
    setup_buttons();
    //  設定メニューで保存した値（無ければ既定値）。スリープ防止の間隔は通信タスクが最初に入れる。
    UiSettings settings;
    if (settings_store_init()){
        settings_store_load(settings);
    }
    g_ui.set_initial_settings(settings);
    g_ui.request_keepalive_interval(settings.keepalive_interval_ms);
    //  先に UI を起こし、フォントの字を揃え終わるのを待ってから Bluetooth を始める
    //  （揃える間はフラッシュを多く読み、もう一方のコアを遅らせるため。ui_task.cpp）。
    start_ui_task(g_ui);
    for (int k = 0; k < 300 && !g_ui.ui_ready(); k++){
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    ESP_LOGI(TAG, "ui ready=%d", (int)g_ui.ui_ready());
    backend.start();
    xTaskCreatePinnedToCore(comm_task, "pabb2_comm", 8192, nullptr, configMAX_PRIORITIES - 3, nullptr, 1);
}
