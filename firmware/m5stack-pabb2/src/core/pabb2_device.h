/*  pabb2_device.h — PABotBase2 のメッセージ層（デバイス側、AutoNSW 独自の実装）
 *
 *  下の層（パケット・ACK・再送・CRC32C・セッション・ストリームの組み立て直し）は、
 *  PA が MIT で公開している PABotBase2FW_ReliableStreamConnection をそのまま使う。
 *  この層は、組み立て直されたバイト列からメッセージを切り出し、標準のメッセージ
 *  （Common/PABotBase2/PABotBase2_MessageProtocol.h と NS1 OEM コントローラー）に応える。
 *
 *  決まり:
 *  - 標準のメッセージの意味と構造を変えない。
 *  - PA が処理しないメッセージ（CQ_COMMAND_DROPPED・独自の拡張）は、拡張の取り決めが
 *    済むまで送らない。PA は処理できないメッセージを受けると、その回の受信処理を
 *    途中でやめるため（PABotBase2_DeviceHandle.cpp の on_recv）。
 *  - 知らない要求には REQUEST_DROPPED で答える（PA はこれを無視するだけで止まらない）。
 */
#ifndef AutoNSW_PABotBase2Device_H
#define AutoNSW_PABotBase2Device_H

#include <stdint.h>
#include <stddef.h>
#include "Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.h"
#include "controller_backend.h"
#include "command_queue.h"
#include "keepalive.h"

namespace AutoNSW{

struct DeviceIdentity{
    uint32_t firmware_version;      //  FIRMWARE_VERSION
    uint8_t program_id;             //  DEVICE_IDENTIFIER（PABB_PID_*）
    const char* name;               //  DEVICE_NAME
};

//  診断用の数（LCD の診断ページ・拡張の GET_DIAGNOSTICS で使う）
struct DeviceCounters{
    uint32_t messages_received = 0;
    uint32_t messages_invalid = 0;
    uint32_t requests_dropped = 0;
    uint32_t sends_deferred = 0;    //  送信バッファが一杯で後回しにした回数
    WallClock last_message_time{};
};

class PABotBase2Device
    : public CommandQueueEvents
    , public PokemonAutomation::ResetListener
{
public:
    PABotBase2Device(
        PokemonAutomation::PABotBase2::ReliableStreamConnectionFW& connection,
        ControllerBackend& backend,
        const DeviceIdentity& identity
    );

    //  通信のタスクから回す: 受信したメッセージを処理し、コマンドキューを進め、
    //  後回しにした送信を出す。
    void process(WallClock now);

    CommandQueue& command_queue(){ return m_queue; }
    const CommandQueue& command_queue() const{ return m_queue; }
    Keepalive& keepalive(){ return m_keepalive; }
    const Keepalive& keepalive() const{ return m_keepalive; }
    const DeviceCounters& counters() const{ return m_counters; }

    //  拡張（AutoNSW との取り決め）が済んでいるか。PA 接続時は常に false。
    bool extension_active() const{ return m_extension_active; }

    //  安全監視（安全停止・色違いでの停止など）とファーム更新の状態。スリープ防止が見る。
    void set_safety_inhibit(bool inhibit){ m_safety_inhibit = inhibit; }
    void set_firmware_updating(bool updating){ m_firmware_updating = updating; }

    //  スリープ防止に渡す今の状況（LCD の表示にも使う）
    KeepaliveConditions keepalive_conditions(WallClock now) const;

    //  コンソールとの切断を PC に知らせる（Bluetooth 層から呼ぶ）
    void notify_console_disconnect(uint32_t reason);
    void notify_player_lights(uint8_t lights);

private:
    //  CommandQueueEvents
    void on_command_finished(uint8_t id, uint32_t device_timestamp) override;
    void on_command_dropped(uint8_t id) override;
    void on_stop_changed(bool stopped, const char* reason) override;
    //  ResetListener
    void on_session_reset() noexcept override;

    void handle_message(const uint8_t* msg, size_t bytes, WallClock now);
    bool handle_extension(const uint8_t* msg, size_t bytes, WallClock now);
    void send_ret(uint8_t id);
    void send_u32(uint8_t opcode, uint8_t id, uint32_t value);
    void send_data(uint8_t opcode, uint8_t id, const void* data, size_t bytes);
    void send_u32_data(uint8_t opcode, uint8_t id, uint32_t value, const void* data, size_t bytes);
    void send_raw(const void* msg, size_t bytes);
    void flush_outbox();

private:
    PokemonAutomation::PABotBase2::ReliableStreamConnectionFW& m_connection;
    ControllerBackend& m_backend;
    DeviceIdentity m_identity;
    CommandQueue m_queue;
    Keepalive m_keepalive;
    DeviceCounters m_counters;

    uint32_t m_logging_flag = 0;
    bool m_extension_active = false;
    bool m_reset_pending = false;
    bool m_safety_inhibit = false;
    bool m_firmware_updating = false;

    //  PC からパケットが最後に届いた時刻（拡張なしの PC が通信中かの判断に使う）
    size_t m_packets_seen = 0;
    bool m_has_pc_packet = false;
    WallClock m_last_pc_packet{};

    //  受信したストリームからメッセージを切り出すバッファ
    static constexpr size_t RX_BUFFER = 512;
    uint8_t m_rx[RX_BUFFER];
    size_t m_rx_size = 0;

    //  送信バッファが一杯で送れなかったメッセージ（順番を保って後で送る）
    static constexpr size_t OUTBOX_BYTES = 2048;
    uint8_t m_outbox[OUTBOX_BYTES];
    size_t m_outbox_size = 0;
};

}
#endif
