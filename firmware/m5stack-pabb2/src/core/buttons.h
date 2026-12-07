/*  buttons.h — 物理ボタン（M5Stack の A・B・C）の押し・離し・長押しの判定（Phase 4）
 *
 *  ESP-IDF に依らない。生の押下の状態（true = 押している）と時刻（ms）を渡すと、チャタリングを除いて出来事を返す。
 *  実機では通信タスクが 1ms ごとに GPIO を読んで回す（緊急停止を UI の描画に待たせないため）。
 *
 *  出来事:
 *    PRESS       押した（チャタリングを除いた直後）。緊急停止はこれで止める（離すのを待たない）
 *    SHORT       長押しにならずに離した
 *    LONG        押したまま long_ms を過ぎた（1 回だけ。離したときに SHORT は出ない）
 */
#ifndef AutoNSW_Buttons_H
#define AutoNSW_Buttons_H

#include <stdint.h>

namespace AutoNSW{

enum class ButtonEvent : uint8_t{ NONE, PRESS, SHORT, LONG };

class ButtonDebouncer{
public:
    static constexpr uint32_t DEFAULT_DEBOUNCE_MS = 30;
    static constexpr uint32_t DEFAULT_LONG_MS = 800;

    explicit ButtonDebouncer(uint32_t debounce_ms = DEFAULT_DEBOUNCE_MS, uint32_t long_ms = DEFAULT_LONG_MS)
        : m_debounce_ms(debounce_ms), m_long_ms(long_ms)
    {}

    //  生の状態を渡す。出来事は 1 回の呼び出しで高々 1 つ。
    ButtonEvent update(bool raw_pressed, uint32_t now_ms){
        if (raw_pressed != m_raw){
            m_raw = raw_pressed;
            m_raw_since = now_ms;
        }
        if (m_raw != m_stable && (uint32_t)(now_ms - m_raw_since) >= m_debounce_ms){
            m_stable = m_raw;
            if (m_stable){
                m_pressed_at = now_ms;
                m_long_sent = false;
                return ButtonEvent::PRESS;
            }
            return m_long_sent ? ButtonEvent::NONE : ButtonEvent::SHORT;
        }
        if (m_stable && !m_long_sent && (uint32_t)(now_ms - m_pressed_at) >= m_long_ms){
            m_long_sent = true;
            return ButtonEvent::LONG;
        }
        return ButtonEvent::NONE;
    }

    bool pressed() const{ return m_stable; }

private:
    uint32_t m_debounce_ms;
    uint32_t m_long_ms;
    bool m_raw = false;
    bool m_stable = false;
    bool m_long_sent = false;
    uint32_t m_raw_since = 0;
    uint32_t m_pressed_at = 0;
};

}
#endif
