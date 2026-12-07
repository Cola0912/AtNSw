/*  lcd_m5stack_gray.hpp — M5Stack GRAY の LCD（ILI9342C、320×240）を LovyanGFX で使う設定
 *
 *  LovyanGFX（lovyan03、MIT / BSD-2-Clause。external/toolchains/LovyanGFX、リポジトリには入れない）。
 *  ピンは docs/phase0_調査報告.md の 8 章（公式資料と一致）:
 *    MOSI 23、MISO 19（SD カードと共用）、SCLK 18、DC 27、CS 14、RST 33、バックライト 32（PWM）。SPI は VSPI（SPI3）。
 *  向きと色の反転は LovyanGFX の自動判定（Panel_M5Stack）と同じにした:
 *    offset_rotation 3・rotation 1。反転は RST のピンを引き下げて読んだ値で決まる（基板の版で違うため）。
 */
#ifndef AutoNSW_Esp32_LcdM5StackGray_HPP
#define AutoNSW_Esp32_LcdM5StackGray_HPP

#define LGFX_USE_V1
#include <LovyanGFX.hpp>

namespace AutoNSW{

class Panel_M5StackGray : public lgfx::Panel_ILI9342{
public:
    Panel_M5StackGray(){
        _cfg.offset_rotation = 3;
        _rotation = 1;
    }
    bool init(bool use_reset) override{
        //  LovyanGFX の Panel_M5Stack と同じ判定（RST を一度プルダウンの入力にして読む）
        _cfg.invert = lgfx::gpio::command(
            (const uint8_t[]){
                lgfx::gpio::command_mode_output,         GPIO_NUM_33,
                lgfx::gpio::command_write_low,           GPIO_NUM_33,
                lgfx::gpio::command_mode_input_pulldown, GPIO_NUM_33,
                lgfx::gpio::command_write_high,          GPIO_NUM_33,
                lgfx::gpio::command_read,                GPIO_NUM_33,
                lgfx::gpio::command_mode_output,         GPIO_NUM_33,
                lgfx::gpio::command_end
            }
        );
        return lgfx::Panel_ILI9342::init(use_reset);
    }
};

class LcdM5StackGray : public lgfx::LGFX_Device{
public:
    LcdM5StackGray(){
        {
            auto cfg = m_bus.config();
            cfg.spi_host = SPI3_HOST;
            cfg.spi_mode = 0;
            cfg.freq_write = 40000000;
            cfg.freq_read = 16000000;
            cfg.spi_3wire = true;
            cfg.use_lock = true;
            cfg.dma_channel = SPI_DMA_CH_AUTO;
            cfg.pin_sclk = 18;
            cfg.pin_mosi = 23;
            cfg.pin_miso = 19;
            cfg.pin_dc = 27;
            m_bus.config(cfg);
            m_panel.setBus(&m_bus);
        }
        {
            auto cfg = m_panel.config();
            cfg.pin_cs = 14;
            cfg.pin_rst = 33;
            cfg.pin_busy = -1;
            cfg.readable = true;
            cfg.bus_shared = true;      //  SD カードと同じ SPI
            m_panel.config(cfg);
        }
        {
            auto cfg = m_light.config();
            cfg.pin_bl = 32;
            cfg.invert = false;
            cfg.freq = 44100;
            cfg.pwm_channel = 7;
            m_light.config(cfg);
            m_panel.setLight(&m_light);
        }
        setPanel(&m_panel);
    }

private:
    lgfx::Bus_SPI m_bus;
    Panel_M5StackGray m_panel;
    lgfx::Light_PWM m_light;
};

}
#endif
