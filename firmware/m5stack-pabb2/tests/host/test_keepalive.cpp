/*  test_keepalive.cpp — スリープ防止（keepalive）と LCD の省電力の単体試験（時刻は手で進める） */

#include <stdio.h>
#include <string.h>
#include <vector>
#include "command_queue.h"
#include "display_power.h"
#include "keepalive.h"

using namespace AutoNSW;
using namespace PokemonAutomation;
using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;
namespace KI = KeepaliveInhibit;

static int failures = 0;
#define CHECK(cond) do{ if (!(cond)){ printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); failures++; } }while(0)

struct Backend : ControllerBackend{
    std::vector<OemController_State0x30> states;
    uint32_t controller_type() const override{ return 0x1180; }
    void set_controller_type(uint32_t, bool) override{}
    void apply_state(const OemController_State0x30& s) override{ states.push_back(s); }
    OemController_Status status() const override{ return OemController_Status{}; }
    void controller_mac(uint8_t out[6]) const override{ memset(out, 0, 6); }
    bool read_spi(uint32_t, uint8_t, uint8_t*) const override{ return false; }
    bool write_spi(uint32_t, uint8_t, const uint8_t*) override{ return false; }
    static bool is_neutral(const OemController_State0x30& s){
        return memcmp(&s, &OemController_State0x30_NEUTRAL_STATE, sizeof(s)) == 0;
    }
    bool last_is_neutral() const{ return !states.empty() && is_neutral(states.back()); }
};
struct Events : CommandQueueEvents{
    void on_command_finished(uint8_t, uint32_t) override{}
    void on_command_dropped(uint8_t) override{}
    void on_stop_changed(bool, const char*) override{}
};

static WallClock T0;
static WallClock at(int64_t ms){ return T0 + milliseconds_to_duration(ms); }

static KeepaliveConditions idle_ok(){
    KeepaliveConditions c;
    c.bt_connected = true;
    return c;
}
//  ms ごとに tick を回す
static void run(Keepalive& k, int64_t from_ms, int64_t to_ms, const KeepaliveConditions& c, int64_t step = 5){
    for (int64_t t = from_ms; t <= to_ms; t += step){
        k.tick(at(t), c);
    }
}
static KeepaliveSettings fast(){
    KeepaliveSettings s;
    s.interval_ms = 10000;
    s.settle_ms = 1000;
    s.recent_input_guard_ms = 2000;
    s.pc_idle_release_ms = 5000;
    return s;
}

int main(){
    T0 = current_time();

    {   //  既定の値（keepalive.py と同じ入力、間隔は仕様の 60 秒、起動時は OFF）
        Backend b; Keepalive k(b);
        CHECK(k.mode() == KeepaliveMode::OFF);
        CHECK(k.settings().interval_ms == 60000);
        CHECK(k.settings().hold_ms == 60);
        CHECK(k.settings().tilt == 614);
        CHECK(k.settings().stick == KeepaliveStick::RIGHT);
        OemController_State0x30 p = k.pulse_state();
        //  右スティック x = 0x800 + 614 = 0xA66、y = 0x800 → 66 0A 80。ボタンは押さない。
        CHECK(p.buttons.right_joystick[0] == 0x66 && p.buttons.right_joystick[1] == 0x0a && p.buttons.right_joystick[2] == 0x80);
        CHECK(p.buttons.button3 == 0 && p.buttons.button4 == 0 && p.buttons.button5 == 0);
        CHECK(memcmp(p.buttons.left_joystick, OemController_State0x30_NEUTRAL_STATE.buttons.left_joystick, 3) == 0);
        run(k, 0, 200000, idle_ok(), 50);
        CHECK(b.states.empty());                                    //  OFF なら何も出さない
        CHECK(k.status(at(200000)).inhibit & KI::MODE_OFF);
    }
    {   //  ALWAYS は利用者の明示が要る
        Backend b; Keepalive k(b);
        CHECK(!k.set_mode(KeepaliveMode::ALWAYS, false, at(0)));
        CHECK(k.mode() == KeepaliveMode::OFF);
        CHECK(k.set_mode(KeepaliveMode::ALWAYS, true, at(0)));
    }
    {   //  ALWAYS: 間隔ごとに出して、hold_ms 後に中立へ戻す
        Backend b; Keepalive k(b);
        k.set_settings(fast(), at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        run(k, 0, 9990, idle_ok());
        CHECK(b.states.empty());
        run(k, 10000, 10200, idle_ok());
        CHECK(b.states.size() == 2);                                //  倒す → 中立
        CHECK(!Backend::is_neutral(b.states[0]) && Backend::is_neutral(b.states[1]));
        KeepaliveStatus s = k.status(at(10200));
        CHECK(s.pulses == 1 && !s.pulse_active && s.ms_until_next > 9000 && s.ms_until_next <= 10000);
        run(k, 10205, 30100, idle_ok());
        CHECK(k.status(at(30100)).pulses == 3);
    }
    {   //  PC の入力でタイマーを数え直す。出している途中の入力は中立に戻さずに譲る
        Backend b; Events e; CommandQueue q(b, e); Keepalive k(b);
        k.set_settings(fast(), at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        run(k, 0, 8000, idle_ok());
        k.on_pc_input(at(8000));                                    //  PC の入力
        q.push(1, 100, OemController_State0x30_NEUTRAL_STATE, at(8000));
        KeepaliveConditions busy = idle_ok();
        busy.command_running = true; busy.queue_not_empty = true;
        run(k, 8005, 8100, busy);
        CHECK(k.status(at(8100)).inhibit & KI::COMMAND_RUNNING);
        q.tick(at(8100));
        run(k, 8105, 18090, idle_ok());
        CHECK(k.status(at(18090)).pulses == 0);                     //  実行の終わり（8.1 秒）から 10 秒たっていない
        run(k, 18100, 18110, idle_ok());
        CHECK(k.status(at(18110)).pulse_active);                    //  PC の入力の実行の終わりから 10 秒
        size_t n = b.states.size();
        k.on_pc_input(at(18120));                                   //  途中で PC が入力
        OemController_State0x30 pressed_a = OemController_State0x30_NEUTRAL_STATE;
        pressed_a.buttons.button3 = 0x08;
        q.push(2, 100, pressed_a, at(18120));
        CHECK(b.states.size() == n + 1 && b.states.back().buttons.button3 == 0x08); //  PC の状態がすぐ入る
        CHECK(k.status(at(18120)).pulses_aborted == 1);
        run(k, 18125, 18300, busy);
        CHECK(b.states.back().buttons.button3 == 0x08);            //  スリープ防止は上書きしない
    }
    {   //  禁止の理由: BT 未接続・ペアリング中・緊急停止・安全停止・ファーム更新・入力方式が未許可
        struct Case{ const char* name; uint32_t bit; void (*set)(KeepaliveConditions&); };
        const Case cases[] = {
            {"bt", KI::BT_DISCONNECTED, [](KeepaliveConditions& c){ c.bt_connected = false; }},
            {"pairing", KI::PAIRING, [](KeepaliveConditions& c){ c.bt_pairing = true; }},
            {"estop", KI::EMERGENCY_STOP, [](KeepaliveConditions& c){ c.emergency_stop = true; }},
            {"safety", KI::SAFETY_INHIBIT, [](KeepaliveConditions& c){ c.safety_inhibit = true; }},
            {"fw", KI::FIRMWARE_UPDATE, [](KeepaliveConditions& c){ c.firmware_updating = true; }},
            {"queue", KI::QUEUE_NOT_EMPTY, [](KeepaliveConditions& c){ c.queue_not_empty = true; }},
            {"pa", KI::PC_WITHOUT_EXTENSION, [](KeepaliveConditions& c){ c.pc_traffic_recent = true; }},
        };
        for (const Case& cs : cases){
            Backend b; Keepalive k(b);
            k.set_settings(fast(), at(0));
            k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
            KeepaliveConditions c = idle_ok();
            cs.set(c);
            run(k, 0, 60000, c, 20);
            bool ok = b.states.empty() && (k.status(at(60000)).inhibit & cs.bit) && k.status(at(60000)).ms_until_next == -1;
            if (!ok){ printf("  case %s\n", cs.name); }
            CHECK(ok);
        }
        Backend b; Keepalive k(b);
        KeepaliveSettings s = fast();
        s.input_allowed = false;                                    //  このゲームでは未確認の入力方式
        k.set_settings(s, at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        run(k, 0, 60000, idle_ok(), 20);
        CHECK(b.states.empty() && (k.status(at(60000)).inhibit & KI::INPUT_NOT_ALLOWED));
    }
    {   //  安全停止中も出す設定（緊急停止はこの設定に依らず出さない）
        Backend b; Keepalive k(b);
        KeepaliveSettings s = fast();
        s.allow_during_safety_stop = true;
        k.set_settings(s, at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        KeepaliveConditions c = idle_ok();
        c.safety_inhibit = true;
        run(k, 0, 11000, c);
        CHECK(k.status(at(11000)).pulses == 1);
        c.emergency_stop = true;
        run(k, 11005, 60000, c, 20);
        CHECK(k.status(at(60000)).pulses == 1);
    }
    {   //  出している途中に緊急停止 → すぐ中立。解除後は待ってから
        Backend b; Keepalive k(b);
        k.set_settings(fast(), at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        run(k, 0, 10010, idle_ok());
        CHECK(k.status(at(10010)).pulse_active);
        KeepaliveConditions c = idle_ok();
        c.emergency_stop = true;
        k.tick(at(10015), c);
        CHECK(!k.status(at(10015)).pulse_active && b.last_is_neutral());
        run(k, 10020, 40000, c, 20);
        CHECK(k.status(at(40000)).pulses == 1);
        k.tick(at(40005), idle_ok());                               //  解除
        CHECK(k.status(at(40005)).inhibit == KI::SETTLING);
        run(k, 40010, 40900, idle_ok());
        CHECK(k.status(at(40900)).pulses == 1);                     //  settle_ms の間は出さない
        run(k, 40905, 41100, idle_ok());
        CHECK(k.status(at(41100)).pulses == 2);
    }
    {   //  BT が切れてつながり直したとき
        Backend b; Keepalive k(b);
        k.set_settings(fast(), at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        KeepaliveConditions off = idle_ok(); off.bt_connected = false;
        run(k, 0, 30000, off, 20);
        CHECK(b.states.empty());
        run(k, 30005, 30900, idle_ok());
        CHECK(b.states.empty());                                    //  つながってすぐは出さない
        run(k, 30905, 31100, idle_ok());
        CHECK(k.status(at(31100)).pulses == 1);
    }
    {   //  RNG_LOCK: 何も出さない。解除で元のモードに戻る。ロック中は他のモードにできない
        Backend b; Keepalive k(b);
        k.set_settings(fast(), at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        run(k, 0, 10010, idle_ok());
        CHECK(k.status(at(10010)).pulse_active);
        k.lock_rng(at(10020));
        k.tick(at(10025), idle_ok());
        CHECK(!k.status(at(10025)).pulse_active && b.last_is_neutral());
        size_t n = b.states.size();
        run(k, 10030, 100000, idle_ok(), 20);
        CHECK(b.states.size() == n);
        CHECK(!k.set_mode(KeepaliveMode::OFF, true, at(100000)));
        CHECK(k.status(at(100000)).inhibit & KI::RNG_LOCK);
        CHECK(k.status(at(100000)).mode_before_lock == KeepaliveMode::ALWAYS);
        k.unlock_rng(true, at(100000));
        CHECK(k.mode() == KeepaliveMode::ALWAYS);
        run(k, 100000, 109000, idle_ok());
        CHECK(b.states.size() == n);                                //  解除の時刻から数え直す
        run(k, 109005, 111200, idle_ok());
        CHECK(b.states.size() == n + 2);
        k.lock_rng(at(120000));
        k.unlock_rng(false, at(120000));
        CHECK(k.mode() == KeepaliveMode::OFF);
    }
    {   //  AUTO: 拡張と許可が要る。期限が切れたら止まる。セッションが切れたら許可が消える
        Backend b; Keepalive k(b);
        k.set_settings(fast(), at(0));
        CHECK(k.set_mode(KeepaliveMode::AUTO, false, at(0)));
        KeepaliveConditions c = idle_ok();
        c.extension_active = true;
        run(k, 0, 30000, c, 20);
        CHECK(b.states.empty() && (k.status(at(30000)).inhibit & KI::AUTO_NOT_PERMITTED));
        k.permit_auto(25000, at(30000));
        run(k, 30000, 54990, c, 5);
        CHECK(k.status(at(54990)).pulses == 3);                     //  許可＋落ち着き 1 秒で 31s、続いて 41s, 51s
        run(k, 54995, 80000, c, 20);
        CHECK(k.status(at(80000)).pulses == 3);                     //  55s で期限切れ
        CHECK(k.status(at(80000)).inhibit & KI::AUTO_NOT_PERMITTED);
        k.permit_auto(0, at(80000));
        k.on_session_lost();
        run(k, 80000, 120000, c, 20);
        CHECK(k.status(at(120000)).pulses == 3);
        KeepaliveConditions no_ext = idle_ok();
        k.permit_auto(0, at(120000));
        run(k, 120000, 160000, no_ext, 20);                         //  拡張なし（PA など）では AUTO は動かない
        CHECK(k.status(at(160000)).pulses == 3);
    }
    {   //  設定の範囲の補正
        Backend b; Keepalive k(b);
        KeepaliveSettings s;
        s.interval_ms = 10; s.hold_ms = 5000; s.tilt = 2047;
        CHECK(!k.set_settings(s, at(0)));
        CHECK(k.settings().interval_ms == KeepaliveSettings::MIN_INTERVAL_MS);
        CHECK(k.settings().hold_ms == KeepaliveSettings::MAX_HOLD_MS);
        CHECK(k.settings().tilt == KeepaliveSettings::MAX_TILT);
        CHECK(k.settings_dirty());
    }
    {   //  方向・スティックの指定
        Backend b; Keepalive k(b);
        KeepaliveSettings s;
        s.stick = KeepaliveStick::LEFT; s.direction = KeepaliveDirection::DOWN; s.tilt = 100;
        k.set_settings(s, at(0));
        OemController_State0x30 p = k.pulse_state();
        //  左スティック x=0x800、y=0x800-100=0x79C → 00 C8 79
        CHECK(p.buttons.left_joystick[0] == 0x00 && p.buttons.left_joystick[1] == 0xc8 && p.buttons.left_joystick[2] == 0x79);
        CHECK(memcmp(p.buttons.right_joystick, OemController_State0x30_NEUTRAL_STATE.buttons.right_joystick, 3) == 0);
    }
    {   //  予約が溜まっていても、間隔は実行し終えた時刻から数える（受け取った時刻ではない）
        Backend b; Events e; CommandQueue q(b, e); Keepalive k(b);
        k.set_settings(fast(), at(0));
        k.set_mode(KeepaliveMode::ALWAYS, true, at(0));
        for (int i = 0; i < 50; i++){                               //  0 秒の時点で 5 秒ぶんの予約
            k.on_pc_input(at(0));
            q.push((uint8_t)i, 100, OemController_State0x30_NEUTRAL_STATE, at(0));
        }
        for (int64_t t = 0; t <= 14990; t += 5){
            q.tick(at(t));
            KeepaliveConditions c = idle_ok();
            c.command_running = q.running();
            c.queue_not_empty = q.size() > 0;
            k.tick(at(t), c);
        }
        CHECK(k.status(at(14990)).pulses == 0);                     //  実行の終わり（5 秒）から 10 秒たっていない
        run(k, 14995, 15100, idle_ok());
        CHECK(k.status(at(15100)).pulses == 1);
    }
    {   //  LCD の省電力: 減光 → 消灯、消灯中のボタンは点けるだけ、緊急停止は効く、知らせで点く
        DisplayPower d(at(0));
        DisplayPowerSettings s;
        s.dim_after_ms = 10000; s.off_after_ms = 30000;
        d.set_settings(s, at(0));
        d.tick(at(9999));   CHECK(d.state() == DisplayPowerState::ON && d.target_brightness() == 128);
        d.tick(at(10000));  CHECK(d.state() == DisplayPowerState::DIM && d.target_brightness() == 16);
        CHECK(d.on_button(false, at(20000)) == ButtonDisposition::HANDLE);    //  減光中は操作として扱う
        d.tick(at(50000));  CHECK(d.state() == DisplayPowerState::OFF && !d.should_render());
        CHECK(d.on_button(false, at(50001)) == ButtonDisposition::WAKE_ONLY);
        CHECK(d.state() == DisplayPowerState::ON);
        d.tick(at(90000));  CHECK(d.state() == DisplayPowerState::OFF);
        CHECK(d.on_button(true, at(90001)) == ButtonDisposition::HANDLE);     //  緊急停止は消灯中でも
        d.tick(at(130000)); CHECK(d.state() == DisplayPowerState::OFF);
        d.on_alert(at(130001));
        CHECK(d.state() == DisplayPowerState::ON);
        s.dim_after_ms = 0; s.off_after_ms = 0;                     //  消さない設定
        d.set_settings(s, at(200000));
        d.tick(at(10000000)); CHECK(d.state() == DisplayPowerState::ON);
    }

    if (failures == 0){
        printf("test_keepalive: OK\n");
        return 0;
    }
    printf("test_keepalive: %d failure(s)\n", failures);
    return 1;
}
