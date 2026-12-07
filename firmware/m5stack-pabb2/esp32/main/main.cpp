/*  main.cpp — ESP32 の入口（骨組み）
 *
 *  今の段階: UART0 の上で PA の通信層・メッセージ層・コマンドキュー・スリープ防止を動かす。
 *  Bluetooth（NS1 Pro の模倣）はまだつないでいない。Switch 側は NoBluetoothBackend（入力を捨てる）。
 *  ホストの模擬（tests/host/host_device_main.cpp）と同じ回し方をする。
 *
 *  タスク:
 *    pabb2_comm  コア 1・高い優先度。通信層の送受信と device.process()。
 *  予定: Bluetooth（コア 0、BTstack）、UI（コア 1、低い優先度）、音。
 */
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_system.h"

#include "Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.h"
#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
#include "pabb2_device.h"
#include "uart_stream.h"

using namespace PokemonAutomation;
using namespace AutoNSW;

namespace{

//  Switch とつながっていない間の代役。入力を捨て、「未接続」を返す。
class NoBluetoothBackend : public ControllerBackend{
public:
    NoBluetoothBackend(){
        memset(m_spi, 0xff, sizeof(m_spi));
    }
    uint32_t controller_type() const override{ return m_type; }
    void set_controller_type(uint32_t type, bool clear_settings) override{
        m_type = type;
        (void)clear_settings;
    }
    void apply_state(const OemController_State0x30& state) override{
        (void)state;
    }
    OemController_Status status() const override{
        OemController_Status s{};
        return s;   //  未接続・ペアリングなし
    }
    void controller_mac(uint8_t out[6]) const override{
        memset(out, 0, 6);
    }
    bool read_spi(uint32_t address, uint8_t bytes, uint8_t* out) const override{
        if (address + bytes > sizeof(m_spi)){
            return false;
        }
        memcpy(out, m_spi + address, bytes);
        return true;
    }
    bool write_spi(uint32_t address, uint8_t bytes, const uint8_t* data) override{
        if (address + bytes > sizeof(m_spi)){
            return false;
        }
        memcpy(m_spi + address, data, bytes);
        return true;
    }

private:
    uint32_t m_type = PABB_CID_NONE;
    uint8_t m_spi[0x8000];
};

const DeviceIdentity IDENTITY{
    2026120700,                 //  AutoNSW 独自ファームの版（日付＋連番）
    PABB_PID_UNSPECIFIED,       //  公式の ESP32 の ID（0x10）を名乗らない
    "AutoNSW-M5Stack-PABB2 (no-bt)",
};

UartStream g_uart;
NoBluetoothBackend* g_backend = nullptr;

void comm_task(void*){
    //  通信層・メッセージ層は起動から終わりまで 1 つだけ（PC が開き直したら ASK_RESET で張り直す）。
    static PABotBase2::ReliableStreamConnectionFW connection(g_uart);
    static PABotBase2Device device(connection, *g_backend, IDENTITY);
    while (true){
        connection.run_recv_events(milliseconds_to_duration(1));
        connection.run_send_events(milliseconds_to_duration(0));
        device.process(current_time());
    }
}

}

extern "C" void app_main(void){
    static NoBluetoothBackend backend;
    g_backend = &backend;
    if (!g_uart.begin()){
        esp_restart();
    }
    xTaskCreatePinnedToCore(comm_task, "pabb2_comm", 8192, nullptr, configMAX_PRIORITIES - 3, nullptr, 1);
}
