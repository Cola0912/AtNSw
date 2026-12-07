/*  ui_bridge.h — 通信タスクと UI タスクの受け渡し
 *
 *  コアの部品（PABotBase2Device・CommandQueue・Keepalive）は通信タスクだけが触る。
 *  通信タスクは 100ms ごとに状態の写し（UiSnapshot）を置き、ボタンの出来事を UI に渡す。
 *  UI タスクは写しを読んで描き、緊急停止の解除などの頼みごとを旗で返す。
 *  緊急停止（C を押した瞬間）は通信タスクがその場で行い、UI を待たない。
 */
#ifndef AutoNSW_Esp32_UiBridge_H
#define AutoNSW_Esp32_UiBridge_H

#include <stdint.h>
#include <string.h>
#include <atomic>
#include <mutex>
#include "autonsw_ext_protocol.h"
#include "buttons.h"
#include "keepalive.h"

namespace AutoNSW{

enum class PhysicalButton : uint8_t{ A = 0, B = 1, C = 2 };

struct UiButtonEvent{
    PhysicalButton button;
    ButtonEvent event;
    bool stopped_at_press;      //  押したときに既に緊急停止中だった（C の長押しで解除の確認を出すため）
};

struct UiSnapshot{
    uint32_t seq = 0;
    uint32_t uptime_ms = 0;

    //  Switch との接続（BtNs1Backend の診断）
    uint32_t controller_type = 0;
    Ext::ControllerDiagnosticsWire diag{};
    bool diag_valid = false;
    uint8_t local_mac[6] = {};
    uint8_t switch_addr[6] = {};

    //  PC
    int64_t ms_since_pc = -1;           //  -1: 一度も来ていない
    bool extension_active = false;      //  AutoNSW（拡張の取り決め済み）
    uint32_t messages_received = 0;
    uint32_t messages_invalid = 0;

    //  入力のキュー・緊急停止
    uint16_t queue_size = 0;
    bool running = false;
    bool stopped = false;
    char stop_reason[40] = {};
    uint32_t finished = 0;
    uint32_t dropped = 0;

    //  スリープ防止
    KeepaliveStatus keepalive{};

    uint32_t firmware_version = 0;
};

class UiBridge{
public:
    //  ---- 通信タスク ----
    void publish(const UiSnapshot& s){
        std::lock_guard<std::mutex> lg(m_lock);
        m_snapshot = s;
        m_snapshot.seq = ++m_seq;
    }
    void push_event(const UiButtonEvent& e){
        std::lock_guard<std::mutex> lg(m_lock);
        if (m_event_count < EVENT_CAPACITY){
            m_events[(m_event_head + m_event_count) % EVENT_CAPACITY] = e;
            m_event_count++;
        }
    }
    bool take_clear_stop_request(){ return m_clear_stop.exchange(false); }

    //  ---- UI タスク ----
    UiSnapshot snapshot() const{
        std::lock_guard<std::mutex> lg(m_lock);
        return m_snapshot;
    }
    bool pop_event(UiButtonEvent& out){
        std::lock_guard<std::mutex> lg(m_lock);
        if (m_event_count == 0){
            return false;
        }
        out = m_events[m_event_head];
        m_event_head = (m_event_head + 1) % EVENT_CAPACITY;
        m_event_count--;
        return true;
    }
    void request_clear_stop(){ m_clear_stop.store(true); }

    //  UI の準備（フォントの字を揃える）が済んだ。済むまで Bluetooth を始めない（main.cpp）。
    void set_ui_ready(){ m_ui_ready.store(true); }
    bool ui_ready() const{ return m_ui_ready.load(); }

private:
    static constexpr size_t EVENT_CAPACITY = 16;
    mutable std::mutex m_lock;
    UiSnapshot m_snapshot;
    uint32_t m_seq = 0;
    UiButtonEvent m_events[EVENT_CAPACITY];
    size_t m_event_head = 0;
    size_t m_event_count = 0;
    std::atomic<bool> m_clear_stop{false};
    std::atomic<bool> m_ui_ready{false};
};

}
#endif
