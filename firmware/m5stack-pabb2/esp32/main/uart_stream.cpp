/*  uart_stream.cpp — 説明は uart_stream.h を参照 */

#include <algorithm>
#include <chrono>
#include "freertos/FreeRTOS.h"
#include "uart_stream.h"

namespace AutoNSW{

bool UartStream::begin(){
    uart_config_t config = {};
    config.baud_rate = BAUD_RATE;
    config.data_bits = UART_DATA_8_BITS;
    config.parity = UART_PARITY_DISABLE;
    config.stop_bits = UART_STOP_BITS_1;
    config.flow_ctrl = UART_HW_FLOWCTRL_DISABLE;
    config.source_clk = UART_SCLK_DEFAULT;
    if (uart_driver_install(PORT, RX_BUFFER, TX_BUFFER, 0, nullptr, 0) != ESP_OK){
        return false;
    }
    if (uart_param_config(PORT, &config) != ESP_OK){
        return false;
    }
    //  UART0 のピン（TX=GPIO1、RX=GPIO3。M5Stack GRAY では CP2104 につながっている）。
    //  コンソールを止めた版（CONFIG_ESP_CONSOLE_NONE）では起動時にこのピンが UART0 につながれないので、はっきり指定する
    //  （NO_CHANGE のままだと PC からの受信はできても応答が届かなかった。2026-12-07 の実機）。
    if (uart_set_pin(PORT, TX_PIN, RX_PIN, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) != ESP_OK){
        return false;
    }
    return true;
}

size_t UartStream::unreliable_send(const void* data, size_t bytes) noexcept{
    //  送信バッファに入れるだけ（一杯なら空くまで待つ）。PC が開いていなくても UART は捨てずに流す。
    int n = uart_write_bytes(PORT, data, bytes);
    if (n > 0){
        m_tx_total += (uint32_t)n;
    }
    return n < 0 ? 0 : (size_t)n;
}

size_t UartStream::unreliable_recv(void* data, size_t max_bytes, const PokemonAutomation::WallDuration& timeout) noexcept{
    if (max_bytes == 0){
        return 0;
    }
    size_t buffered = 0;
    uart_get_buffered_data_len(PORT, &buffered);
    if (buffered == 0){
        //  1 バイト目が来るまでだけ待つ（uart_read_bytes は max_bytes 揃うまで待つため）
        int64_t ms = std::chrono::duration_cast<std::chrono::milliseconds>(timeout).count();
        TickType_t ticks = ms <= 0 ? 0 : std::max<TickType_t>(1, pdMS_TO_TICKS(ms));
        int n = uart_read_bytes(PORT, data, 1, ticks);
        if (n <= 0){
            return 0;
        }
        uart_get_buffered_data_len(PORT, &buffered);
        size_t more = std::min(buffered, max_bytes - 1);
        if (more > 0){
            int m = uart_read_bytes(PORT, (uint8_t*)data + 1, more, 0);
            if (m > 0){
                m_rx_total += 1 + (uint32_t)m;
                return 1 + (size_t)m;
            }
        }
        m_rx_total += 1;
        return 1;
    }
    int n = uart_read_bytes(PORT, data, std::min(buffered, max_bytes), 0);
    if (n > 0){
        m_rx_total += (uint32_t)n;
    }
    return n < 0 ? 0 : (size_t)n;
}

}
