/*  command_queue.cpp — 説明は command_queue.h を参照 */

#include "command_queue.h"

namespace AutoNSW{

using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;

static const WallClock BOOT_TIME = PokemonAutomation::current_time();

uint32_t CommandQueue::device_timestamp(WallClock now){
    return (uint32_t)std::chrono::duration_cast<std::chrono::milliseconds>(now - BOOT_TIME).count();
}

CommandQueue::CommandQueue(ControllerBackend& backend, CommandQueueEvents& events)
    : m_backend(backend)
    , m_events(events)
    , m_items{}
{}

bool CommandQueue::push(uint8_t id, uint16_t milliseconds, const OemController_State0x30& state, WallClock now){
    if (m_stopped){
        m_dropped_count++;
        m_events.on_command_dropped(id);
        return false;
    }
    if (m_replace_on_next){
        //  置き換え: 実行中と予約は PC 側で既に待ちを消しているので、知らせずに捨てる。
        m_replace_on_next = false;
        drop_all(false);
    }
    if (m_count >= CAPACITY){
        //  PC は CQ_CAPACITY を超えて送らない約束なので、ここに来るのは PC 側の誤り。
        m_dropped_count++;
        m_events.on_command_dropped(id);
        return false;
    }
    Command& c = m_items[(m_head + m_count) % CAPACITY];
    c.id = id;
    c.milliseconds = milliseconds;
    c.state = state;
    m_count++;
    if (!m_running){
        start_head(now);
    }
    return true;
}

void CommandQueue::cancel(WallClock now){
    m_replace_on_next = false;
    drop_all(false);
    go_neutral();
    (void)now;
}

void CommandQueue::replace_on_next(){
    if (m_count == 0){
        return;
    }
    m_replace_on_next = true;
}

void CommandQueue::on_session_reset(WallClock now){
    //  新しいセッションの PC は前のセッションの予約を知らない。
    cancel(now);
}

void CommandQueue::tick(WallClock now){
    //  1 回の tick で複数のコマンドが終わることもある（0ms のコマンドや処理の遅れ）。
    while (m_running){
        const Command& c = m_items[m_head];
        WallClock end = m_started + PokemonAutomation::milliseconds_to_duration(c.milliseconds);
        if (now < end){
            return;
        }
        uint8_t id = c.id;
        pop_head();
        m_finished_count++;
        m_events.on_command_finished(id, device_timestamp(end));
        if (m_count > 0){
            //  前のコマンドの終わりの時刻から次を始める（ずれを積み重ねない）。
            start_head(end);
        }else{
            m_running = false;
            go_neutral();
        }
    }
}

void CommandQueue::emergency_stop(const char* reason, WallClock now){
    //  1. 新しい入力を禁止  2. 実行中を終える  3. 予約を捨てる  4-5. 中立に戻す  6. 停止を保つ
    m_stopped = true;
    m_stop_reason = reason ? reason : "";
    m_replace_on_next = false;
    drop_all(true);
    go_neutral();
    (void)now;
    m_events.on_stop_changed(true, m_stop_reason);
}

void CommandQueue::clear_stop(){
    if (!m_stopped){
        return;
    }
    m_stopped = false;
    m_stop_reason = "";
    m_events.on_stop_changed(false, "");
}

void CommandQueue::start_head(WallClock start){
    m_running = true;
    m_started = start;
    m_backend.apply_state(m_items[m_head].state);
}

void CommandQueue::pop_head(){
    m_head = (m_head + 1) % CAPACITY;
    m_count--;
}

void CommandQueue::drop_all(bool notify){
    while (m_count > 0){
        uint8_t id = m_items[m_head].id;
        pop_head();
        m_dropped_count++;
        if (notify){
            m_events.on_command_dropped(id);
        }
    }
    m_running = false;
}

void CommandQueue::go_neutral(){
    m_backend.apply_state(OemController_State0x30_NEUTRAL_STATE);
}

}
