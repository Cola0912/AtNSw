/*  keepalive.h — Switch の自動スリープを防ぐ入力（Phase 14）
 *
 *  PC 側の games/frlg/scripts/keepalive.py（右スティックを右へ 30% 倒して 60ms、45 秒ごと）を
 *  ファームへ移したもの。Switch 本体の設定は変えない。
 *
 *  モード:
 *    OFF       無効（起動時は必ずこれ）
 *    AUTO      AutoNSW が拡張プロトコルで「待機中」と許可している間だけ（許可には期限がある）
 *    ALWAYS    PC の有無に依らない。利用者が明示的に選んだときだけ設定できる
 *    RNG_LOCK  乱数調整中。スリープ防止を含め、ファームが自分から出す入力を一切しない
 *
 *  優先度: 通常のコントローラー入力より低い。PC からのコマンドが届いたら、出している途中の
 *  入力はその場で終え（中立にも戻さず、PC の状態がそのまま入る）、タイマーを最初から数え直す。
 *  コマンドキューに予約があるとき・実行中・緊急停止中などは出さない（InhibitReason）。
 */
#ifndef AutoNSW_Keepalive_H
#define AutoNSW_Keepalive_H

#include <stdint.h>
#include <stddef.h>
#include "PabbTime.h"
#include "controller_backend.h"

namespace AutoNSW{

using PokemonAutomation::WallClock;
using PokemonAutomation::WallDuration;

enum class KeepaliveMode : uint8_t{
    OFF         = 0,
    AUTO        = 1,
    ALWAYS      = 2,
    RNG_LOCK    = 3,
};
const char* keepalive_mode_name(KeepaliveMode mode);

enum class KeepaliveStick : uint8_t{ LEFT = 0, RIGHT = 1 };
enum class KeepaliveDirection : uint8_t{ RIGHT = 0, LEFT = 1, UP = 2, DOWN = 3 };

//  入力を出さない理由（複数が同時に立つ）。LCD と拡張の状態の取得で使う。
namespace KeepaliveInhibit{
    constexpr uint32_t MODE_OFF             = 1u << 0;
    constexpr uint32_t AUTO_NOT_PERMITTED   = 1u << 1;  //  AUTO だが AutoNSW の許可がない・期限切れ
    constexpr uint32_t RNG_LOCK             = 1u << 2;
    constexpr uint32_t COMMAND_RUNNING      = 1u << 3;
    constexpr uint32_t QUEUE_NOT_EMPTY      = 1u << 4;
    constexpr uint32_t RECENT_INPUT         = 1u << 5;  //  PC からの入力の直後
    constexpr uint32_t PAIRING              = 1u << 6;
    constexpr uint32_t BT_DISCONNECTED      = 1u << 7;
    constexpr uint32_t EMERGENCY_STOP       = 1u << 8;
    constexpr uint32_t SAFETY_INHIBIT       = 1u << 9;  //  安全停止・色違いでの停止など
    constexpr uint32_t FIRMWARE_UPDATE      = 1u << 10;
    constexpr uint32_t PC_WITHOUT_EXTENSION = 1u << 11; //  PA など拡張なしの PC が通信中
    constexpr uint32_t INPUT_NOT_ALLOWED    = 1u << 12; //  今の入力方式がこのゲームで許可されていない
    constexpr uint32_t SETTLING             = 1u << 13; //  禁止が解けた直後の待ち
}

struct KeepaliveSettings{
    uint32_t interval_ms    = 60000;    //  入力の間隔（最後の入力・最後の PC の入力から数える）
    uint16_t hold_ms        = 60;       //  倒している時間（keepalive.py と同じ。最小値は実機で測る）
    uint16_t tilt           = 614;      //  中央からの傾き（12bit、2047 が最大。614 ≒ 30% は keepalive.py と同じ）
    KeepaliveStick stick    = KeepaliveStick::RIGHT;
    KeepaliveDirection direction = KeepaliveDirection::RIGHT;
    //  この入力方式を今のゲームで使ってよいか（PC がゲームごとの表から設定する）。
    //  ALWAYS で PC なしに動かすときもこの値を見る。既定は FRLG で確かめた右スティックなので true。
    bool input_allowed      = true;
    char profile[16]        = "frlg";   //  入力方式の出どころ（ゲーム名など、表示用）
    //  安全停止・色違いでの停止中も出すか（既定は出さない）。緊急停止中はこの値に依らず出さない。
    bool allow_during_safety_stop = false;
    //  拡張なしの PC（PA など）の通信が途絶えてから、ALWAYS を再開するまでの時間
    uint32_t pc_idle_release_ms = 120000;
    //  PC の入力の直後に出さない時間・禁止が解けてから出すまでの待ち
    uint32_t recent_input_guard_ms = 3000;
    uint32_t settle_ms      = 3000;

    static constexpr uint32_t MIN_INTERVAL_MS = 1000;
    static constexpr uint32_t MAX_INTERVAL_MS = 30 * 60 * 1000;
    static constexpr uint16_t MIN_HOLD_MS = 15;     //  NS1 の無線の入力レポートは約 15ms ごと
    static constexpr uint16_t MAX_HOLD_MS = 500;
    static constexpr uint16_t MAX_TILT = 1024;      //  50%。「必要最小限」から外れる大きさは受け付けない

    //  範囲外の値を直す。直したら true。
    bool clamp();
};

//  ファームの他の部分から集めた「今の状況」。毎回の tick で渡す。
struct KeepaliveConditions{
    bool bt_connected = false;          //  Switch とつながり、入力を受け付ける状態
    bool bt_pairing = false;
    bool command_running = false;
    bool queue_not_empty = false;
    bool emergency_stop = false;
    bool safety_inhibit = false;
    bool firmware_updating = false;
    bool extension_active = false;      //  AutoNSW と拡張の取り決めが済んでいる
    bool pc_traffic_recent = false;     //  拡張なしの PC から pc_idle_release_ms 以内に通信があった
};

struct KeepaliveStatus{
    KeepaliveMode mode;
    KeepaliveMode mode_before_lock;
    bool enabled;                       //  mode が OFF でない
    bool pulse_active;                  //  今まさに入力を出している
    bool auto_permitted;
    uint32_t inhibit;                   //  KeepaliveInhibit のビット
    uint32_t pulses;                    //  出した回数
    uint32_t pulses_aborted;            //  途中で PC の入力に譲った回数
    int64_t ms_since_last_pulse;        //  -1: まだ一度も出していない
    int64_t ms_since_last_activity;     //  最後の入力（PC かスリープ防止）から
    int64_t ms_until_next;              //  -1: 禁止中で見込みなし
    int64_t auto_permit_ms_left;        //  -1: 期限なし or 許可なし
};

class Keepalive{
public:
    explicit Keepalive(ControllerBackend& backend);

    //  ---- モード ----
    //  ALWAYS は user_explicit（M5Stack の設定メニュー、または利用者が PC で明示的に選んだ）が要る。
    //  RNG_LOCK 中に別のモードへ変えるには、先に unlock_rng() を呼ぶ。成否を返す。
    bool set_mode(KeepaliveMode mode, bool user_explicit, WallClock now);
    void lock_rng(WallClock now);               //  RNG_LOCK にして、元のモードを覚える
    void unlock_rng(bool restore, WallClock now);   //  restore=true なら元のモード、false なら OFF
    KeepaliveMode mode() const{ return m_mode; }

    //  AUTO の許可（AutoNSW から）。lease_ms=0 は取り消すまで（セッションが切れても消える）。
    void permit_auto(uint32_t lease_ms, WallClock now);
    void revoke_auto();
    //  PC のセッションが替わった・拡張が切れた。AUTO の許可を消す。
    void on_session_lost();

    //  ---- 設定 ----
    const KeepaliveSettings& settings() const{ return m_settings; }
    //  範囲外は直して入れる。直したら false を返す（入れた値は settings() で確かめる）。
    bool set_settings(const KeepaliveSettings& settings, WallClock now);
    bool settings_dirty() const{ return m_settings_dirty; }     //  NVS への保存が要る
    void clear_settings_dirty(){ m_settings_dirty = false; }

    //  ---- 入力との関係 ----
    //  PC からコマンドが届いた（キューへ積む前に呼ぶ）。出している途中なら、中立に戻さずに終える
    //  （このあとキューが PC の状態を入れる）。タイマーを数え直す。
    void on_pc_input(WallClock now);

    //  定期的に呼ぶ。条件がそろい、時刻が来たら入力を出し、hold_ms 後に中立へ戻す。
    void tick(WallClock now, const KeepaliveConditions& c);

    KeepaliveStatus status(WallClock now) const;

    //  今の設定で出す入力（試験・表示用）
    OemController_State0x30 pulse_state() const;

private:
    uint32_t compute_inhibit(WallClock now, const KeepaliveConditions& c) const;
    void end_pulse(WallClock now, bool go_neutral);
    void restart_timer(WallClock now);

private:
    ControllerBackend& m_backend;
    KeepaliveSettings m_settings;
    bool m_settings_dirty = false;

    KeepaliveMode m_mode = KeepaliveMode::OFF;
    KeepaliveMode m_mode_before_lock = KeepaliveMode::OFF;

    bool m_auto_permitted = false;
    bool m_auto_has_deadline = false;
    WallClock m_auto_deadline{};

    bool m_pulse_active = false;
    WallClock m_pulse_end{};

    WallClock m_last_activity;          //  最後の入力（PC かスリープ防止）
    bool m_has_pulsed = false;
    WallClock m_last_pulse{};
    bool m_has_pc_input = false;
    WallClock m_last_pc_input{};

    bool m_was_inhibited = true;
    WallClock m_settle_until{};
    uint32_t m_last_inhibit = KeepaliveInhibit::MODE_OFF;

    uint32_t m_pulses = 0;
    uint32_t m_pulses_aborted = 0;
};

}
#endif
