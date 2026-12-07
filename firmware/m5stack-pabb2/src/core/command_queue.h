/*  command_queue.h — PABotBase2 のコマンドキュー（デバイス側）と緊急停止
 *
 *  PC から届いた「この状態を ms ミリ秒保つ」コマンドを順に実行する。
 *  - 前のコマンドの終わりの時刻を次の始まりにして、時間のずれを積み重ねない。
 *  - キューが空になったら、入力を中立（全ボタン離す・スティック中央）に戻す。
 *    （公式ファームの空のときの動作は未確認。安全のため中立にする。docs の試験項目を参照）
 *  - CQ_CANCEL: 実行中と予約をすべて捨てて中立に戻す。PA は送った時点で自分の待ちを
 *    消すので、捨てたコマンドの完了は知らせない（標準の仕様どおり）。
 *  - CQ_REPLACE_ON_NEXT: 次のコマンドが届いた時点で、実行中と予約をそれに置き換える。
 *  - 緊急停止: 予約を捨てて中立に戻し、解除されるまで新しいコマンドを実行しない。
 *    完了と偽る通知は出さない。拡張モード（AutoNSW と取り決め済み）のときだけ、
 *    標準の CQ_COMMAND_DROPPED で「捨てた」と知らせる（PA はこの通知を処理しないため）。
 */
#ifndef AutoNSW_CommandQueue_H
#define AutoNSW_CommandQueue_H

#include <stdint.h>
#include <stddef.h>
#include "PabbTime.h"
#include "controller_backend.h"

namespace AutoNSW{

using PokemonAutomation::WallClock;
using PokemonAutomation::WallDuration;

class CommandQueueEvents{
public:
    virtual ~CommandQueueEvents() = default;
    //  コマンドが保持時間を終えた（CQ_COMMAND_FINISHED を送る）
    virtual void on_command_finished(uint8_t id, uint32_t device_timestamp) = 0;
    //  コマンドを実行せずに捨てた（拡張モードのときだけ CQ_COMMAND_DROPPED を送る）
    virtual void on_command_dropped(uint8_t id) = 0;
    //  緊急停止の状態が変わった
    virtual void on_stop_changed(bool stopped, const char* reason) = 0;
};

class CommandQueue{
public:
    static constexpr size_t CAPACITY = 64;     //  CQ_CAPACITY で PC に知らせる値

    struct Command{
        uint8_t id;
        uint16_t milliseconds;
        OemController_State0x30 state;
    };

    CommandQueue(ControllerBackend& backend, CommandQueueEvents& events);

    //  PC からのコマンドを積む。満杯・停止中なら false（停止中は dropped を通知）。
    bool push(uint8_t id, uint16_t milliseconds, const OemController_State0x30& state, WallClock now);

    void cancel(WallClock now);             //  CQ_CANCEL
    void replace_on_next();                 //  CQ_REPLACE_ON_NEXT
    void on_session_reset(WallClock now);   //  ASK_RESET を受けた（予約は前のセッションのもの）

    //  定期的に呼ぶ（実機は 1ms 程度ごと）。保持時間が終わったコマンドを進める。
    void tick(WallClock now);

    //  緊急停止とその解除。解除しても古い予約は戻さない（停止時に捨てている）。
    void emergency_stop(const char* reason, WallClock now);
    void clear_stop();
    bool stopped() const{ return m_stopped; }
    const char* stop_reason() const{ return m_stop_reason; }

    //  表示・診断用
    size_t size() const{ return m_count; }
    bool running() const{ return m_running; }
    const Command* current() const{ return m_running ? &m_items[m_head] : nullptr; }
    const Command* next() const{ return m_count >= 2 ? &m_items[(m_head + 1) % CAPACITY] : nullptr; }
    uint32_t finished_count() const{ return m_finished_count; }
    uint32_t dropped_count() const{ return m_dropped_count; }

    //  CQ_COMMAND_FINISHED に載せる時刻（起動からのミリ秒、下位 32bit）
    static uint32_t device_timestamp(WallClock now);

private:
    void start_head(WallClock start);
    void pop_head();
    void drop_all(bool notify);
    void go_neutral();

private:
    ControllerBackend& m_backend;
    CommandQueueEvents& m_events;

    Command m_items[CAPACITY];
    size_t m_head = 0;
    size_t m_count = 0;

    bool m_running = false;             //  m_items[m_head] を実行中
    WallClock m_started;                //  実行中のコマンドの開始時刻
    bool m_replace_on_next = false;

    bool m_stopped = false;
    const char* m_stop_reason = "";

    uint32_t m_finished_count = 0;
    uint32_t m_dropped_count = 0;
};

}
#endif
