/*  controller_backend.h — Switch 側（Bluetooth）を抽象化した境界
 *
 *  実機では bluetooth_controller（NS1 Pro コントローラーの模倣）が実装し、
 *  ホストの試験ではシミュレーターが実装する。PABotBase2 のメッセージ層と
 *  コマンドキューは、この境界の向こうが実機かどうかを知らない。
 */
#ifndef AutoNSW_ControllerBackend_H
#define AutoNSW_ControllerBackend_H

#include <stdint.h>
#include <stddef.h>
#include "Common/ControllerStates/NintendoSwitch_OemController_State.h"

namespace AutoNSW{

using PokemonAutomation::NintendoSwitch::OemController_State0x30;
using PokemonAutomation::NintendoSwitch::OemController_Status;

class ControllerBackend{
public:
    virtual ~ControllerBackend() = default;

    //  今のコントローラー種別（PABB_CID_*）。未選択は PABB_CID_NONE。
    virtual uint32_t controller_type() const = 0;
    //  種別を切り替える。clear_settings はペアリング情報も消す（PA の RESET_TO_CONTROLLER）。
    virtual void set_controller_type(uint32_t type, bool clear_settings) = 0;

    //  Switch へ送る入力の状態を差し替える。次の入力レポートから反映される。
    //  呼び出し側（コマンドキュー）の文脈で呼ばれるので、すぐに戻ること。
    virtual void apply_state(const OemController_State0x30& state) = 0;

    //  REQUEST_STATUS 用（接続・操作可能・ペアリング済み、プレイヤーランプ、相手の MAC）
    virtual OemController_Status status() const = 0;

    //  ペアリングの最中か（スリープ防止はこの間は入力を出さない）
    virtual bool pairing_in_progress() const{ return false; }

    //  診断（拡張の GET_DIAGNOSTICS で PC へ返す。Ext::ControllerDiagnosticsWire の形）。対応しなければ 0。
    virtual size_t diagnostics(uint8_t* out, size_t max_bytes) const{ (void)out; (void)max_bytes; return 0; }

    //  CONTROLLER_MAC_ADDRESS 用（自分の Bluetooth MAC）
    virtual void controller_mac(uint8_t out[6]) const = 0;

    //  模倣しているコントローラーの SPI フラッシュ（色・補正値など）の読み書き
    virtual bool read_spi(uint32_t address, uint8_t bytes, uint8_t* out) const = 0;
    virtual bool write_spi(uint32_t address, uint8_t bytes, const uint8_t* data) = 0;
};

}
#endif
