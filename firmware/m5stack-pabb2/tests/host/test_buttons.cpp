//  ボタンの判定（src/core/buttons.h）の試験
#include <stdio.h>
#include <stdlib.h>
#include "buttons.h"

using namespace AutoNSW;

static int g_fail = 0;
#define CHECK(cond) do{ if (!(cond)){ fprintf(stderr, "NG %s:%d %s\n", __FILE__, __LINE__, #cond); g_fail++; } }while(0)

//  [from, to) の間、毎 ms 同じ生の状態を渡し、出来事を集める
struct Run{
    ButtonDebouncer& b;
    int press = 0, shorts = 0, longs = 0;
    uint32_t first_press_ms = 0, first_long_ms = 0;
    void feed(bool raw, uint32_t from, uint32_t to){
        for (uint32_t i = 0, n = to - from; i < n; i++){
            uint32_t t = from + i;
            switch (b.update(raw, t)){
            case ButtonEvent::PRESS: if (!press) first_press_ms = t; press++; break;
            case ButtonEvent::SHORT: shorts++; break;
            case ButtonEvent::LONG: if (!longs) first_long_ms = t; longs++; break;
            default: break;
            }
        }
    }
};

int main(){
    {   //  短押し: 押してから 30ms で PRESS、離して 30ms で SHORT
        ButtonDebouncer b;
        Run r{b};
        r.feed(false, 0, 100);
        r.feed(true, 100, 300);
        r.feed(false, 300, 400);
        CHECK(r.press == 1 && r.shorts == 1 && r.longs == 0);
        CHECK(r.first_press_ms == 130);
    }
    {   //  チャタリング（30ms 未満の揺れ）は無視
        ButtonDebouncer b;
        Run r{b};
        for (uint32_t t = 0; t < 200; t += 20){
            r.feed(true, t, t + 10);
            r.feed(false, t + 10, t + 20);
        }
        r.feed(false, 200, 300);
        CHECK(r.press == 0 && r.shorts == 0 && r.longs == 0);
    }
    {   //  長押し: 押してから 800ms で LONG が 1 回。離しても SHORT は出ない
        ButtonDebouncer b;
        Run r{b};
        r.feed(true, 0, 2000);
        r.feed(false, 2000, 2100);
        CHECK(r.press == 1 && r.longs == 1 && r.shorts == 0);
        CHECK(r.first_long_ms == 30 + 800);
    }
    {   //  押している間の短い揺れでは離したことにならない
        ButtonDebouncer b;
        Run r{b};
        r.feed(true, 0, 300);
        r.feed(false, 300, 310);
        r.feed(true, 310, 500);
        r.feed(false, 500, 600);
        CHECK(r.press == 1 && r.shorts == 1);
    }
    {   //  時刻の桁あふれ（uint32 の一周）をまたいでも正しい
        ButtonDebouncer b;
        Run r{b};
        uint32_t base = 0xFFFFFF00u;
        r.feed(false, base, base + 10);
        r.feed(true, base + 10, base + 10 + 1000);
        CHECK(r.press == 1 && r.longs == 1);
    }
    if (g_fail){
        fprintf(stderr, "test_buttons: %d failed\n", g_fail);
        return 1;
    }
    printf("test_buttons: OK\n");
    return 0;
}
