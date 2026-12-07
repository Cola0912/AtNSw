/*  uart_stream.h — PC とつなぐ UART0（CP2104 経由の USB シリアル）
 *
 *  PA の通信層（ReliableStreamConnectionFW）が使う UnreliableStreamConnectionPolling を UART0 で実装する。
 *  ホストの試験では同じ役を UartLikeTcp（tests/host/host_device_main.cpp）が受け持つ。
 *  UART0 は PC との通信だけに使い、ログは出さない（sdkconfig.defaults で止めている）。
 */
#ifndef AutoNSW_Esp32_UartStream_H
#define AutoNSW_Esp32_UartStream_H

#include <stddef.h>
#include <stdint.h>
#include "driver/uart.h"
#include "Common/Cpp/StreamConnections/PollingStreamConnections.h"

namespace AutoNSW{

class UartStream : public PokemonAutomation::UnreliableStreamConnectionPolling{
public:
    static constexpr uart_port_t PORT = UART_NUM_0;
    static constexpr int BAUD_RATE = 921600;        //  公式 PABotBase2-ESP32 と同じ
    static constexpr int RX_BUFFER = 4096;
    static constexpr int TX_BUFFER = 4096;
    static constexpr int TX_PIN = 1;
    static constexpr int RX_PIN = 3;

    //  UART0 を設定する。失敗したら false。
    bool begin();

    size_t unreliable_send(const void* data, size_t bytes) noexcept override;
    size_t unreliable_recv(void* data, size_t max_bytes, const PokemonAutomation::WallDuration& timeout) noexcept override;

    //  調査用（受け取った・送ったバイト数）
    uint32_t rx_total() const{ return m_rx_total; }
    uint32_t tx_total() const{ return m_tx_total; }

private:
    volatile uint32_t m_rx_total = 0;
    volatile uint32_t m_tx_total = 0;
};

}
#endif
