/*  test_command_queue.cpp — コマンドキューと緊急停止の単体試験（時刻は手で進める） */

#include <stdio.h>
#include <string.h>
#include <vector>
#include "command_queue.h"

using namespace AutoNSW;
using namespace PokemonAutomation;
using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;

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
    bool last_is_neutral() const{
        return !states.empty() && memcmp(&states.back(), &OemController_State0x30_NEUTRAL_STATE, sizeof(OemController_State0x30)) == 0;
    }
};

struct Events : CommandQueueEvents{
    std::vector<uint8_t> finished, dropped;
    std::vector<uint32_t> finished_ts;
    int stop_changes = 0;
    void on_command_finished(uint8_t id, uint32_t ts) override{ finished.push_back(id); finished_ts.push_back(ts); }
    void on_command_dropped(uint8_t id) override{ dropped.push_back(id); }
    void on_stop_changed(bool, const char*) override{ stop_changes++; }
};

static OemController_State0x30 pressed(uint8_t button3){
    OemController_State0x30 s = OemController_State0x30_NEUTRAL_STATE;
    s.buttons.button3 = button3;
    return s;
}
static WallClock at(WallClock t0, int ms){ return t0 + milliseconds_to_duration(ms); }

int main(){
    const WallClock t0 = current_time();

    {   //  順に実行し、終わりの時刻を次の始まりにする（tick が遅れてもずれない）
        Backend b; Events e; CommandQueue q(b, e);
        for (int i = 0; i < 50; i++){
            q.push((uint8_t)i, 100, pressed(i % 2 ? 0x08 : 0x00), t0);
        }
        CHECK(q.size() == 50);
        q.tick(at(t0, 99));
        CHECK(e.finished.empty());
        q.tick(at(t0, 2503));                   //  遅れた tick でも 25 個ちょうど終わる
        CHECK(e.finished.size() == 25);
        q.tick(at(t0, 5000));
        CHECK(e.finished.size() == 50);
        CHECK(e.finished_ts.back() - e.finished_ts.front() == 4900);   //  100ms 間隔ちょうど
        CHECK(!q.running());
        CHECK(b.last_is_neutral());             //  空になったら中立
    }
    {   //  CQ_CANCEL: 捨てて中立。完了も破棄も知らせない（PA は送った時点で待ちを消す）
        Backend b; Events e; CommandQueue q(b, e);
        q.push(1, 1000, pressed(0x08), t0);
        q.push(2, 1000, pressed(0x04), t0);
        q.cancel(at(t0, 10));
        CHECK(q.size() == 0);
        CHECK(e.finished.empty() && e.dropped.empty());
        CHECK(b.last_is_neutral());
    }
    {   //  CQ_REPLACE_ON_NEXT: 次のコマンドで置き換える
        Backend b; Events e; CommandQueue q(b, e);
        q.push(1, 1000, pressed(0x08), t0);
        q.push(2, 1000, pressed(0x04), t0);
        q.replace_on_next();
        q.tick(at(t0, 10));
        CHECK(q.size() == 2);                   //  次が来るまでは続ける
        q.push(3, 50, pressed(0x01), at(t0, 20));
        CHECK(q.size() == 1 && q.current()->id == 3);
        q.tick(at(t0, 70));
        CHECK(e.finished.size() == 1 && e.finished[0] == 3);
    }
    {   //  緊急停止: 予約を捨てて中立、停止中は実行しない、解除しても古い予約は戻らない
        Backend b; Events e; CommandQueue q(b, e);
        q.push(1, 1000, pressed(0x08), t0);
        q.push(2, 1000, pressed(0x04), t0);
        q.emergency_stop("test", at(t0, 10));
        CHECK(q.stopped());
        CHECK(q.size() == 0);
        CHECK(e.dropped.size() == 2);
        CHECK(e.finished.empty());              //  完了と偽らない
        CHECK(b.last_is_neutral());
        size_t n_states = b.states.size();
        CHECK(!q.push(3, 100, pressed(0x08), at(t0, 20)));
        CHECK(b.states.size() == n_states);     //  停止中の入力は Switch へ出さない
        CHECK(e.dropped.size() == 3);
        q.clear_stop();
        CHECK(!q.stopped() && q.size() == 0);
        CHECK(e.stop_changes == 2);
        CHECK(q.push(4, 100, pressed(0x08), at(t0, 30)));
        q.tick(at(t0, 130));
        CHECK(e.finished.size() == 1 && e.finished[0] == 4);
    }
    {   //  満杯
        Backend b; Events e; CommandQueue q(b, e);
        for (size_t i = 0; i < CommandQueue::CAPACITY; i++){
            CHECK(q.push((uint8_t)i, 10, pressed(0), t0));
        }
        CHECK(!q.push(200, 10, pressed(0), t0));
        CHECK(e.dropped.size() == 1);
    }

    if (failures == 0){
        printf("test_command_queue: OK\n");
        return 0;
    }
    printf("test_command_queue: %d failure(s)\n", failures);
    return 1;
}
