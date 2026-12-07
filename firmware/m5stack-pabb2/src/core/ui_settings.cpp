/*  ui_settings.cpp — 説明は ui_settings.h を参照 */
#include "keepalive.h"
#include "ui_settings.h"

namespace AutoNSW{

namespace{

constexpr uint8_t VERSION = 1;
constexpr uint32_t MIN_TIMEOUT_MS = 10000;
constexpr uint32_t MAX_TIMEOUT_MS = 24u * 3600 * 1000;
constexpr uint8_t MIN_BRIGHTNESS = 8;       //  これより暗いと見えないので受け付けない

void put32(uint8_t* p, uint32_t v){
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}
uint32_t get32(const uint8_t* p){
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

bool timeout_ok(uint32_t ms){
    return ms == 0 || (ms >= MIN_TIMEOUT_MS && ms <= MAX_TIMEOUT_MS);
}

}

uint32_t next_option(const uint32_t* options, size_t count, uint32_t current){
    if (count == 0){
        return current;
    }
    for (size_t k = 0; k < count; k++){
        if (options[k] == current){
            return options[(k + 1) % count];
        }
    }
    //  選択肢に無い値: それより大きい最初の選択肢（0 は「しない」なので比べない）
    uint32_t best = 0;
    bool found = false;
    for (size_t k = 0; k < count; k++){
        uint32_t v = options[k];
        if (v != 0 && v > current && (!found || v < best)){
            best = v;
            found = true;
        }
    }
    return found ? best : options[0];
}

void encode_ui_settings(const UiSettings& s, uint8_t out[UI_SETTINGS_BLOB_SIZE]){
    for (size_t k = 0; k < UI_SETTINGS_BLOB_SIZE; k++){
        out[k] = 0;
    }
    out[0] = 'U';
    out[1] = 'S';
    out[2] = VERSION;
    out[3] = s.start_page;
    out[4] = s.brightness;
    put32(out + 8, s.dim_after_ms);
    put32(out + 12, s.off_after_ms);
    put32(out + 16, s.keepalive_interval_ms);
}

bool decode_ui_settings(const uint8_t* data, size_t size, UiSettings& out){
    if (data == nullptr || size != UI_SETTINGS_BLOB_SIZE || data[0] != 'U' || data[1] != 'S' || data[2] != VERSION){
        return false;
    }
    const UiSettings defaults;
    UiSettings s;
    s.start_page = data[3] < UiSettingsOptions::START_PAGE_COUNT ? data[3] : defaults.start_page;
    s.brightness = data[4] >= MIN_BRIGHTNESS ? data[4] : defaults.brightness;
    uint32_t dim = get32(data + 8);
    uint32_t off = get32(data + 12);
    uint32_t interval = get32(data + 16);
    s.dim_after_ms = timeout_ok(dim) ? dim : defaults.dim_after_ms;
    s.off_after_ms = timeout_ok(off) ? off : defaults.off_after_ms;
    s.keepalive_interval_ms = interval >= KeepaliveSettings::MIN_INTERVAL_MS && interval <= KeepaliveSettings::MAX_INTERVAL_MS
        ? interval : defaults.keepalive_interval_ms;
    out = s;
    return true;
}

}
