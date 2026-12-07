/*  main.cpp — ESP32 の入口
 *
 *  UART0 の上で PA の通信層・メッセージ層・コマンドキュー・スリープ防止を動かし、
 *  Bluetooth（BTstack）で Switch に NS1 のワイヤレス Pro コントローラーとしてつなぐ。
 *  ホストの模擬（tests/host/host_device_main.cpp）と同じ回し方をする。
 *
 *  タスク:
 *    pabb2_comm  コア 1・高い優先度。通信層の送受信と device.process()。
 *    btstack     コア 0。Bluetooth（bt_ns1_backend.cpp）。
 *  予定: UI（LCD・ボタン、コア 1、低い優先度）、音。
 */
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "esp_system.h"
#include "esp_log.h"

#include "Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.h"
#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
#include "bt_ns1_backend.h"
#include "pabb2_device.h"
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

void comm_task(void*){
    //  通信層・メッセージ層は起動から終わりまで 1 つだけ（PC が開き直したら ASK_RESET で張り直す）。
    static PABotBase2::ReliableStreamConnectionFW connection(g_uart);
    static PABotBase2Device device(connection, *g_backend, IDENTITY);
    ESP_LOGI(TAG, "comm task started");
#if CONFIG_LOG_MAXIMUM_LEVEL >= 3
    int64_t next_log = esp_timer_get_time() + 3000000;
#endif
    while (true){
        connection.run_recv_events(milliseconds_to_duration(1));
        connection.run_send_events(milliseconds_to_duration(0));
        device.process(current_time());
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
    backend.start();
    xTaskCreatePinnedToCore(comm_task, "pabb2_comm", 8192, nullptr, configMAX_PRIORITIES - 3, nullptr, 1);
}
