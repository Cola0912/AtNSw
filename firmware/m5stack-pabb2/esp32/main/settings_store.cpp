/*  settings_store.cpp — 説明は settings_store.h を参照 */
#include "nvs.h"
#include "nvs_flash.h"
#include "settings_store.h"

namespace AutoNSW{

namespace{
constexpr const char* NAMESPACE = "autonsw";
constexpr const char* KEY = "ui";
bool g_ready = false;
}

bool settings_store_init(){
    //  空きが無い・版が違うときに消すのは BTstack に任せる（今までと同じ振る舞いにする）
    g_ready = nvs_flash_init() == ESP_OK;
    return g_ready;
}

bool settings_store_load(UiSettings& out){
    if (!g_ready){
        return false;
    }
    nvs_handle_t h;
    if (nvs_open(NAMESPACE, NVS_READONLY, &h) != ESP_OK){
        return false;   //  まだ一度も保存していない
    }
    uint8_t blob[UI_SETTINGS_BLOB_SIZE];
    size_t size = sizeof(blob);
    bool ok = nvs_get_blob(h, KEY, blob, &size) == ESP_OK && decode_ui_settings(blob, size, out);
    nvs_close(h);
    return ok;
}

bool settings_store_save(const UiSettings& s){
    if (!g_ready){
        return false;
    }
    nvs_handle_t h;
    if (nvs_open(NAMESPACE, NVS_READWRITE, &h) != ESP_OK){
        return false;
    }
    uint8_t blob[UI_SETTINGS_BLOB_SIZE];
    encode_ui_settings(s, blob);
    bool ok = nvs_set_blob(h, KEY, blob, sizeof(blob)) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

}
