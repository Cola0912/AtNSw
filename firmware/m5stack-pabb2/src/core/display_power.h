/*  display_power.h — M5Stack 自身の LCD の省電力（Phase 14.7）
 *
 *  Switch のスリープ防止（keepalive）とは別のもの。ここが決めるのは LCD のバックライトの
 *  明るさだけで、Bluetooth・USB シリアル・コマンドキュー・緊急停止・スリープ防止には触れない。
 *  ESP32 のディープスリープ・ライトスリープは使わない（Bluetooth の接続を保つため）。
 *
 *  状態: ON（設定の輝度）→ 操作なしで dim_after_ms → DIM（低い輝度）→ off_after_ms → OFF（消灯）
 *  - 消灯中のボタンは「点けるだけ」にして、ページ切り替えなどの操作にはしない（見えないまま操作しないため）。
 *    ただし緊急停止（C の短押し）は消灯中でもそのまま効かせる。
 *  - 緊急停止・色違い・エラーなどの知らせがあれば自動で点ける。
 */
#ifndef AutoNSW_DisplayPower_H
#define AutoNSW_DisplayPower_H

#include <stdint.h>
#include "PabbTime.h"

namespace AutoNSW{

using PokemonAutomation::WallClock;

struct DisplayPowerSettings{
    uint8_t brightness = 128;           //  点灯中の輝度（0〜255）
    uint8_t dim_brightness = 16;        //  減光中の輝度
    uint32_t dim_after_ms = 60000;      //  操作がなくなってから減光するまで（0: 減光しない）
    uint32_t off_after_ms = 300000;     //  操作がなくなってから消灯するまで（0: 消灯しない）
};

enum class DisplayPowerState : uint8_t{ ON, DIM, OFF };

enum class ButtonDisposition : uint8_t{
    HANDLE,         //  ボタンの操作として扱う
    WAKE_ONLY,      //  画面を点けるだけ。操作としては捨てる
};

class DisplayPower{
public:
    explicit DisplayPower(WallClock now) : m_last_activity(now){}

    void set_settings(const DisplayPowerSettings& s, WallClock now){ m_settings = s; m_last_activity = now; update(now); }
    const DisplayPowerSettings& settings() const{ return m_settings; }

    //  ボタンが押された。emergency は緊急停止の操作（消灯中でも効かせる）。
    ButtonDisposition on_button(bool emergency, WallClock now){
        DisplayPowerState before = m_state;
        m_last_activity = now;
        m_state = DisplayPowerState::ON;
        if (emergency){
            return ButtonDisposition::HANDLE;
        }
        return before == DisplayPowerState::OFF ? ButtonDisposition::WAKE_ONLY : ButtonDisposition::HANDLE;
    }

    //  緊急停止・色違い・エラー・Claude への引き継ぎ要求など、見てほしい知らせ
    void on_alert(WallClock now){
        m_last_activity = now;
        m_state = DisplayPowerState::ON;
    }

    void tick(WallClock now){ update(now); }

    DisplayPowerState state() const{ return m_state; }
    uint8_t target_brightness() const{
        switch (m_state){
        case DisplayPowerState::ON:  return m_settings.brightness;
        case DisplayPowerState::DIM: return m_settings.dim_brightness;
        case DisplayPowerState::OFF: return 0;
        }
        return m_settings.brightness;
    }
    //  消灯中は描画もしない（描画のタスクが見る）
    bool should_render() const{ return m_state != DisplayPowerState::OFF; }

private:
    void update(WallClock now){
        auto idle = now - m_last_activity;
        using PokemonAutomation::milliseconds_to_duration;
        if (m_settings.off_after_ms != 0 && idle >= milliseconds_to_duration(m_settings.off_after_ms)){
            m_state = DisplayPowerState::OFF;
        }else if (m_settings.dim_after_ms != 0 && idle >= milliseconds_to_duration(m_settings.dim_after_ms)){
            m_state = DisplayPowerState::DIM;
        }else{
            m_state = DisplayPowerState::ON;
        }
    }

private:
    DisplayPowerSettings m_settings;
    DisplayPowerState m_state = DisplayPowerState::ON;
    WallClock m_last_activity;
};

}
#endif
