//  設定メニューの値と保存の形（src/core/ui_settings）の試験
#include <stdio.h>
#include <string.h>
#include "keepalive.h"
#include "ui_settings.h"

using namespace AutoNSW;

static int g_fail = 0;
#define CHECK(cond) do{ if (!(cond)){ fprintf(stderr, "NG %s:%d %s\n", __FILE__, __LINE__, #cond); g_fail++; } }while(0)

int main(){
    namespace O = UiSettingsOptions;
    {   //  既定値が他の部品の既定と同じで、選択肢に入っている
        UiSettings s;
        KeepaliveSettings k;
        CHECK(s.keepalive_interval_ms == k.interval_ms);
        CHECK(next_option(O::BRIGHTNESS, s.brightness) == 192);
        CHECK(next_option(O::DIM_AFTER_MS, s.dim_after_ms) == 120000);
        CHECK(next_option(O::OFF_AFTER_MS, s.off_after_ms) == 600000);
        CHECK(next_option(O::KEEPALIVE_INTERVAL_MS, s.keepalive_interval_ms) == 120000);
    }
    {   //  一巡する
        CHECK(next_option(O::BRIGHTNESS, 255) == 32);
        CHECK(next_option(O::DIM_AFTER_MS, 300000) == 0);       //  しない
        CHECK(next_option(O::DIM_AFTER_MS, 0) == 30000);
        CHECK(next_option(O::KEEPALIVE_INTERVAL_MS, 600000) == 30000);
        uint32_t v = O::OFF_AFTER_MS[0];
        for (size_t k = 0; k < sizeof(O::OFF_AFTER_MS) / sizeof(O::OFF_AFTER_MS[0]); k++){
            v = next_option(O::OFF_AFTER_MS, v);
        }
        CHECK(v == O::OFF_AFTER_MS[0]);
    }
    {   //  選択肢に無い値（PC が入れた 50 秒など）
        CHECK(next_option(O::KEEPALIVE_INTERVAL_MS, 50000) == 60000);
        CHECK(next_option(O::KEEPALIVE_INTERVAL_MS, 20 * 60000) == 30000);
        CHECK(next_option(O::BRIGHTNESS, 100) == 128);
        CHECK(next_option(O::DIM_AFTER_MS, 3600000) == 30000);
    }
    {   //  保存の形の往復
        UiSettings s;
        s.brightness = 64;
        s.dim_after_ms = 0;
        s.off_after_ms = 1800000;
        s.start_page = 2;
        s.keepalive_interval_ms = 45000;
        uint8_t blob[UI_SETTINGS_BLOB_SIZE];
        encode_ui_settings(s, blob);
        CHECK(blob[0] == 'U' && blob[1] == 'S' && blob[2] == 1);
        UiSettings r;
        CHECK(decode_ui_settings(blob, sizeof(blob), r));
        CHECK(r == s);

        //  形が違うものは読まず、値を変えない
        UiSettings untouched;
        untouched.brightness = 200;
        UiSettings t = untouched;
        CHECK(!decode_ui_settings(blob, sizeof(blob) - 1, t) && t == untouched);
        uint8_t bad[UI_SETTINGS_BLOB_SIZE];
        memcpy(bad, blob, sizeof(bad));
        bad[2] = 2;
        CHECK(!decode_ui_settings(bad, sizeof(bad), t) && t == untouched);
        bad[2] = 1; bad[0] = 'X';
        CHECK(!decode_ui_settings(bad, sizeof(bad), t) && t == untouched);
        CHECK(!decode_ui_settings(nullptr, 0, t));

        //  範囲外の値は既定に戻す
        memcpy(bad, blob, sizeof(bad));
        bad[3] = 9;                                 //  ページ
        bad[4] = 2;                                 //  暗すぎる
        bad[8] = 5; bad[9] = 0; bad[10] = 0; bad[11] = 0;           //  5ms
        bad[12] = 0xFF; bad[13] = 0xFF; bad[14] = 0xFF; bad[15] = 0xFF;
        bad[16] = 1; bad[17] = 0; bad[18] = 0; bad[19] = 0;         //  1ms
        CHECK(decode_ui_settings(bad, sizeof(bad), t));
        UiSettings d;
        CHECK(t == d);
    }
    if (g_fail){
        fprintf(stderr, "test_ui_settings: %d failed\n", g_fail);
        return 1;
    }
    printf("test_ui_settings: OK\n");
    return 0;
}
