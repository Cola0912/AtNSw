/*  PabbTime.h — AutoNSW 独自の実装（PA の公開ソースには含まれていない）
 *
 *  PA の FW 側通信層（PABotBase2FW_ReliableStreamConnection など）は、PABB2_FIRMWARE を
 *  定義すると "PabbTime.h" を読む。公式ファームウェアのこのファイルは非公開なので、
 *  公開されている PC 側の Common/Cpp/Time.h と同じ名前・意味の型と関数をここで用意する。
 *
 *  ESP-IDF も std::chrono::steady_clock（esp_timer 由来）を使えるので、ホストと実機で共通。
 *  steady_clock は 64bit で巻き戻らないので、wrapsafe_* は単純な比較でよい。
 */
#ifndef AutoNSW_PabbTime_H
#define AutoNSW_PabbTime_H

#include <stdint.h>
#include <chrono>

namespace PokemonAutomation{

using WallClock = std::chrono::steady_clock::time_point;
using WallDuration = std::chrono::steady_clock::duration;

constexpr WallDuration milliseconds_to_duration(int64_t milliseconds){
    return std::chrono::duration_cast<WallDuration>(std::chrono::milliseconds(milliseconds));
}
inline bool wrapsafe_cmplt(WallClock x, WallClock y){ return x < y; }
inline bool wrapsafe_cmpgt(WallClock x, WallClock y){ return x > y; }
inline bool wrapsafe_cmple(WallClock x, WallClock y){ return x <= y; }
inline bool wrapsafe_cmpge(WallClock x, WallClock y){ return x >= y; }

inline WallClock current_time(){
    return std::chrono::steady_clock::now();
}

}
#endif
