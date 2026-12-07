/*  settings_store.h — 設定メニューの値（ui_settings.h）を NVS の名前空間 "autonsw" に置く
 *
 *  BTstack の名前空間 "BTstack"（ペアリングの情報）には触れない。NVS が読めないときは何も消さずに既定値で動く。
 */
#ifndef AutoNSW_Esp32_SettingsStore_H
#define AutoNSW_Esp32_SettingsStore_H

#include "ui_settings.h"

namespace AutoNSW{

//  NVS を使えるようにする（BTstack も同じことをする。二度呼んでよい）。消去はしない。
bool settings_store_init();
//  読めたら true。無い・壊れているときは false で、out は既定値のまま。
bool settings_store_load(UiSettings& out);
bool settings_store_save(const UiSettings& s);

}
#endif
