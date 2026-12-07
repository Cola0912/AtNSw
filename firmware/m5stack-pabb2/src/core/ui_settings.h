/*  ui_settings.h — LCD の設定メニューで変える値と、その保存の形（Phase 10）
 *
 *  保存するもの: 画面の明るさ・暗くするまで・消すまで・最初のページ・スリープ防止の間隔。
 *  保存しないもの: スリープ防止のモード（起動時は必ず OFF。keepalive.h）。
 *  保存先は NVS の名前空間 "autonsw"（esp32/main/settings_store）。ここは ESP-IDF に依らない（ホストで試験する）。
 *
 *  保存の形（20 バイト、小さい方が先）:
 *    [0..1] 'U' 'S'  [2] 版 1  [3] 最初のページ  [4] 明るさ  [5..7] 0
 *    [8..11] 暗くするまで（ms）  [12..15] 消すまで（ms）  [16..19] スリープ防止の間隔（ms）
 */
#ifndef AutoNSW_UiSettings_H
#define AutoNSW_UiSettings_H

#include <stddef.h>
#include <stdint.h>

namespace AutoNSW{

struct UiSettings{
    uint8_t brightness = 128;               //  点灯中の輝度（display_power.h の既定と同じ）
    uint32_t dim_after_ms = 60000;          //  0: 暗くしない
    uint32_t off_after_ms = 300000;         //  0: 消さない
    uint8_t start_page = 0;                 //  起動したときのページ
    uint32_t keepalive_interval_ms = 60000; //  keepalive.h の既定と同じ

    bool operator==(const UiSettings& x) const{
        return brightness == x.brightness && dim_after_ms == x.dim_after_ms && off_after_ms == x.off_after_ms
            && start_page == x.start_page && keepalive_interval_ms == x.keepalive_interval_ms;
    }
    bool operator!=(const UiSettings& x) const{ return !(*this == x); }
};

//  メニューで選べる値（B を押すたびに次へ。最後の次は最初）
namespace UiSettingsOptions{
    constexpr uint32_t BRIGHTNESS[] = { 32, 64, 128, 192, 255 };
    constexpr uint32_t DIM_AFTER_MS[] = { 30000, 60000, 120000, 300000, 0 };
    constexpr uint32_t OFF_AFTER_MS[] = { 120000, 300000, 600000, 1800000, 0 };
    constexpr uint32_t KEEPALIVE_INTERVAL_MS[] = { 30000, 45000, 60000, 120000, 300000, 600000 };
    constexpr uint8_t START_PAGE_COUNT = 4;     //  状態・Switch との接続・スリープ防止・本体（設定のページからは始めない）
}

//  今の値の次の選択肢。今の値が選択肢に無ければ（PC が別の値を入れたときなど）、それより大きい最初の選択肢。
//  それも無ければ最初の選択肢。
uint32_t next_option(const uint32_t* options, size_t count, uint32_t current);
template <size_t N>
uint32_t next_option(const uint32_t (&options)[N], uint32_t current){
    return next_option(options, N, current);
}

//  保存の形
constexpr size_t UI_SETTINGS_BLOB_SIZE = 20;
void encode_ui_settings(const UiSettings& s, uint8_t out[UI_SETTINGS_BLOB_SIZE]);
//  読めたら true。形が違う・版が違うときは false（out は変えない）。範囲外の値は既定に戻す。
bool decode_ui_settings(const uint8_t* data, size_t size, UiSettings& out);

}
#endif
