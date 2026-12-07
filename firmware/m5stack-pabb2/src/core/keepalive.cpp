/*  keepalive.cpp — 説明は keepalive.h を参照 */

#include <string.h>
#include "keepalive.h"

namespace AutoNSW{

using PokemonAutomation::milliseconds_to_duration;
using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;
namespace KI = KeepaliveInhibit;

//  緊急停止など、出している途中でもすぐにやめる理由
static constexpr uint32_t ABORT_REASONS =
    KI::MODE_OFF | KI::AUTO_NOT_PERMITTED | KI::RNG_LOCK | KI::PAIRING | KI::BT_DISCONNECTED |
    KI::EMERGENCY_STOP | KI::SAFETY_INHIBIT | KI::FIRMWARE_UPDATE | KI::PC_WITHOUT_EXTENSION |
    KI::INPUT_NOT_ALLOWED;

const char* keepalive_mode_name(KeepaliveMode mode){
    switch (mode){
    case KeepaliveMode::OFF:        return "OFF";
    case KeepaliveMode::AUTO:       return "AUTO";
    case KeepaliveMode::ALWAYS:     return "ALWAYS";
    case KeepaliveMode::RNG_LOCK:   return "RNG_LOCK";
    }
    return "?";
}

static int64_t ms_between(WallClock from, WallClock to){
    return std::chrono::duration_cast<std::chrono::milliseconds>(to - from).count();
}

bool KeepaliveSettings::clamp(){
    bool changed = false;
    auto fix = [&](auto& v, auto lo, auto hi){
        if (v < lo){ v = lo; changed = true; }
        if (v > hi){ v = hi; changed = true; }
    };
    fix(interval_ms, MIN_INTERVAL_MS, MAX_INTERVAL_MS);
    fix(hold_ms, MIN_HOLD_MS, MAX_HOLD_MS);
    fix(tilt, (uint16_t)1, MAX_TILT);
    if ((uint8_t)stick > 1){ stick = KeepaliveStick::RIGHT; changed = true; }
    if ((uint8_t)direction > 3){ direction = KeepaliveDirection::RIGHT; changed = true; }
    fix(pc_idle_release_ms, (uint32_t)1000, (uint32_t)(60 * 60 * 1000));
    fix(recent_input_guard_ms, (uint32_t)0, (uint32_t)60000);
    fix(settle_ms, (uint32_t)0, (uint32_t)60000);
    if (profile[sizeof(profile) - 1] != '\0'){ profile[sizeof(profile) - 1] = '\0'; changed = true; }
    return changed;
}

Keepalive::Keepalive(ControllerBackend& backend)
    : m_backend(backend)
    , m_last_activity(PokemonAutomation::current_time())
{}

bool Keepalive::set_mode(KeepaliveMode mode, bool user_explicit, WallClock now){
    if ((uint8_t)mode > (uint8_t)KeepaliveMode::RNG_LOCK){
        return false;
    }
    if (mode == KeepaliveMode::RNG_LOCK){
        lock_rng(now);
        return true;
    }
    if (m_mode == KeepaliveMode::RNG_LOCK){
        return false;   //  乱数調整のロックは unlock_rng() でしか外さない
    }
    if (mode == KeepaliveMode::ALWAYS && !user_explicit){
        return false;
    }
    if (mode != m_mode){
        m_mode = mode;
        restart_timer(now);
    }
    return true;
}

void Keepalive::lock_rng(WallClock now){
    if (m_mode != KeepaliveMode::RNG_LOCK){
        m_mode_before_lock = m_mode;
        m_mode = KeepaliveMode::RNG_LOCK;
    }
    //  出している途中の入力は、次の tick（ABORT_REASONS）ですぐに終える。
    (void)now;
}

void Keepalive::unlock_rng(bool restore, WallClock now){
    if (m_mode != KeepaliveMode::RNG_LOCK){
        return;
    }
    m_mode = restore ? m_mode_before_lock : KeepaliveMode::OFF;
    m_mode_before_lock = KeepaliveMode::OFF;
    restart_timer(now);
}

void Keepalive::permit_auto(uint32_t lease_ms, WallClock now){
    m_auto_permitted = true;
    m_auto_has_deadline = lease_ms != 0;
    m_auto_deadline = now + milliseconds_to_duration(lease_ms);
}

void Keepalive::revoke_auto(){
    m_auto_permitted = false;
    m_auto_has_deadline = false;
}

void Keepalive::on_session_lost(){
    revoke_auto();
}

bool Keepalive::set_settings(const KeepaliveSettings& settings, WallClock now){
    KeepaliveSettings s = settings;
    bool changed = s.clamp();
    m_settings = s;
    m_settings_dirty = true;
    (void)now;
    return !changed;
}

void Keepalive::on_pc_input(WallClock now){
    if (m_pulse_active){
        //  中立に戻さない。このあとコマンドキューが PC の状態を入れる。
        m_pulse_active = false;
        m_pulses_aborted++;
    }
    m_has_pc_input = true;
    m_last_pc_input = now;
    m_last_activity = now;
}

OemController_State0x30 Keepalive::pulse_state() const{
    OemController_State0x30 s = OemController_State0x30_NEUTRAL_STATE;
    int x = 0x800, y = 0x800;
    const int t = m_settings.tilt;
    switch (m_settings.direction){
    case KeepaliveDirection::RIGHT: x += t; break;
    case KeepaliveDirection::LEFT:  x -= t; break;
    case KeepaliveDirection::UP:    y += t; break;      //  上が大きい値（pabb2.py と同じ）
    case KeepaliveDirection::DOWN:  y -= t; break;
    }
    if (x > 0xfff) x = 0xfff;
    if (y > 0xfff) y = 0xfff;
    if (x < 0) x = 0;
    if (y < 0) y = 0;
    uint8_t* stick = m_settings.stick == KeepaliveStick::RIGHT
        ? s.buttons.right_joystick
        : s.buttons.left_joystick;
    stick[0] = (uint8_t)(x & 0xff);
    stick[1] = (uint8_t)(((x >> 8) & 0x0f) | ((y & 0x0f) << 4));
    stick[2] = (uint8_t)((y >> 4) & 0xff);
    return s;
}

uint32_t Keepalive::compute_inhibit(WallClock now, const KeepaliveConditions& c) const{
    uint32_t r = 0;
    switch (m_mode){
    case KeepaliveMode::OFF:
        r |= KI::MODE_OFF;
        break;
    case KeepaliveMode::RNG_LOCK:
        r |= KI::RNG_LOCK;
        break;
    case KeepaliveMode::AUTO:
        if (!m_auto_permitted || !c.extension_active
            || (m_auto_has_deadline && now >= m_auto_deadline)
        ){
            r |= KI::AUTO_NOT_PERMITTED;
        }
        break;
    case KeepaliveMode::ALWAYS:
        if (c.pc_traffic_recent && !c.extension_active){
            r |= KI::PC_WITHOUT_EXTENSION;
        }
        break;
    }
    if (c.command_running)      r |= KI::COMMAND_RUNNING;
    if (c.queue_not_empty)      r |= KI::QUEUE_NOT_EMPTY;
    if (m_has_pc_input && now - m_last_pc_input < milliseconds_to_duration(m_settings.recent_input_guard_ms)){
        r |= KI::RECENT_INPUT;
    }
    if (c.bt_pairing)           r |= KI::PAIRING;
    if (!c.bt_connected)        r |= KI::BT_DISCONNECTED;
    if (c.emergency_stop)       r |= KI::EMERGENCY_STOP;
    if (c.safety_inhibit && !m_settings.allow_during_safety_stop) r |= KI::SAFETY_INHIBIT;
    if (c.firmware_updating)    r |= KI::FIRMWARE_UPDATE;
    if (!m_settings.input_allowed) r |= KI::INPUT_NOT_ALLOWED;
    return r;
}

void Keepalive::tick(WallClock now, const KeepaliveConditions& c){
    if (m_auto_permitted && m_auto_has_deadline && now >= m_auto_deadline){
        revoke_auto();
    }
    const uint32_t inhibit = compute_inhibit(now, c);

    //  PC の予約入力を実行している間は、ずっと「操作中」。間隔は実行し終えた時刻から数える
    //  （受け取った時刻から数えると、予約が溜まっていたときに実行直後に入力してしまう）。
    if (c.command_running || c.queue_not_empty){
        m_last_activity = now;
    }

    if (m_pulse_active){
        if (inhibit & ABORT_REASONS){
            //  緊急停止・乱数調整のロックなどは、出している途中でもすぐに中立へ。
            //  ただし PC のコマンドが動いているなら、その状態を上書きしない。
            end_pulse(now, !(c.command_running || c.queue_not_empty));
        }else if (now >= m_pulse_end){
            end_pulse(now, !(c.command_running || c.queue_not_empty));
        }else{
            m_last_inhibit = inhibit;
            return;
        }
    }

    if (inhibit != 0){
        m_was_inhibited = true;
        m_last_inhibit = inhibit;
        return;
    }
    if (m_was_inhibited){
        m_was_inhibited = false;
        m_settle_until = now + milliseconds_to_duration(m_settings.settle_ms);
    }
    if (now < m_settle_until){
        m_last_inhibit = KI::SETTLING;
        return;
    }
    m_last_inhibit = 0;

    if (now - m_last_activity < milliseconds_to_duration(m_settings.interval_ms)){
        return;
    }

    m_backend.apply_state(pulse_state());
    m_pulse_active = true;
    m_pulse_end = now + milliseconds_to_duration(m_settings.hold_ms);
    m_has_pulsed = true;
    m_last_pulse = now;
    m_last_activity = now;
    m_pulses++;
}

void Keepalive::end_pulse(WallClock now, bool go_neutral){
    m_pulse_active = false;
    if (go_neutral){
        m_backend.apply_state(OemController_State0x30_NEUTRAL_STATE);
    }
    (void)now;
}

void Keepalive::restart_timer(WallClock now){
    m_last_activity = now;
    m_was_inhibited = true;
}

KeepaliveStatus Keepalive::status(WallClock now) const{
    KeepaliveStatus s{};
    s.mode = m_mode;
    s.mode_before_lock = m_mode_before_lock;
    s.enabled = m_mode != KeepaliveMode::OFF;
    s.pulse_active = m_pulse_active;
    s.auto_permitted = m_auto_permitted && !(m_auto_has_deadline && now >= m_auto_deadline);
    s.inhibit = m_last_inhibit;
    s.pulses = m_pulses;
    s.pulses_aborted = m_pulses_aborted;
    s.ms_since_last_pulse = m_has_pulsed ? ms_between(m_last_pulse, now) : -1;
    s.ms_since_last_activity = ms_between(m_last_activity, now);
    //  待てば出せる理由（時間で解ける）だけなら、次の見込みを出す。
    const uint32_t waitable = KI::RECENT_INPUT | KI::SETTLING;
    if ((m_last_inhibit & ~waitable) != 0){
        s.ms_until_next = -1;
    }else{
        WallClock due = m_last_activity + milliseconds_to_duration(m_settings.interval_ms);
        if (m_last_inhibit & KI::SETTLING && m_settle_until > due){
            due = m_settle_until;
        }
        int64_t left = ms_between(now, due);
        s.ms_until_next = left < 0 ? 0 : left;
    }
    if (s.auto_permitted && m_auto_has_deadline){
        s.auto_permit_ms_left = ms_between(now, m_auto_deadline);
    }else{
        s.auto_permit_ms_left = -1;
    }
    return s;
}

}
