/*  bt_ns1_backend.h — Bluetooth で Switch（NS1）に「ワイヤレス Pro コントローラー」としてつなぐ
 *
 *  ControllerBackend の実機の実装。中身の振る舞いは src/core/ns1_pro_protocol（ホストで試験済み）に任せ、
 *  ここは BTstack とのつなぎ（HID 機器・SDP・GAP・再接続・送る間隔）だけを持つ。
 *
 *  タスク:
 *    BTstack は専用のタスク（コア 0）で動く。BTstack の関数はそのタスクの中だけで呼ぶ。
 *    通信タスク（コア 1）からの呼び出し（apply_state・set_controller_type・SPI の読み書き・状態の取得）は、
 *    排他（m_lock）と atomic で受け渡し、BTstack の操作が要るものは btstack_run_loop_execute_on_main_thread で頼む。
 *
 *  保存（BTstack の TLV → NVS の名前空間 "BTstack"）:
 *    リンクキー（BTstack が保存）、つないだ Switch のアドレス、コントローラーの種類（電源を入れ直しても自動で再接続するため。
 *    AutoNSW の自動操作は種類を設定せず wait_connected だけで待つので、公式ファームと同じく覚えておく必要がある）。
 */
#ifndef AutoNSW_Esp32_BtNs1Backend_H
#define AutoNSW_Esp32_BtNs1Backend_H

#include <stdint.h>
#include <atomic>
#include <mutex>
#include "controller_backend.h"
#include "ns1_pro_protocol.h"

namespace AutoNSW{

//  Bluetooth 側の段階（診断・LCD 用）
enum class BtState : uint8_t{
    OFF             = 0,    //  種類が NONE（Bluetooth を使わない）
    STARTING        = 1,    //  Bluetooth の起動中
    WAITING_PAIR    = 2,    //  ペアリング待ち（Switch の「持ちかた/順番を変える」の画面で見つけてもらう）
    RECONNECTING    = 3,    //  覚えている Switch へつなぎに行っている
    HANDSHAKE       = 4,    //  つながった。Switch の初期化の要求に答えている
    READY           = 5,    //  入力を受け付ける状態
    SUSPENDED       = 6,    //  Switch から切断を求められた（スリープなど）。PC の入力が来るまで自分からはつながない
};

class BtNs1Backend : public ControllerBackend{
public:
    BtNs1Backend();

    //  BTstack のタスクを起こす（1 回だけ）。
    void start();

    //  ---- ControllerBackend（通信タスクから呼ばれる） ----
    uint32_t controller_type() const override{ return m_type.load(); }
    void set_controller_type(uint32_t type, bool clear_settings) override;
    void apply_state(const OemController_State0x30& state) override;
    OemController_Status status() const override;
    bool pairing_in_progress() const override{ return m_state.load() == BtState::WAITING_PAIR; }
    void controller_mac(uint8_t out[6]) const override;
    bool read_spi(uint32_t address, uint8_t bytes, uint8_t* out) const override;
    bool write_spi(uint32_t address, uint8_t bytes, const uint8_t* data) override;
    size_t diagnostics(uint8_t* out, size_t max_bytes) const override;

    BtState state() const{ return m_state.load(); }

    //  ---- BTstack のタスクの中だけで使う（static の入口から呼ばれる） ----
    void bt_task_main();
    void on_hci_packet(uint8_t packet_type, uint16_t channel, uint8_t* packet, uint16_t size);
    void on_report_data(uint16_t cid, uint8_t report_type, uint16_t report_id, int size, uint8_t* report);
    void on_report_timer();
    void on_reconnect_timer();
    void on_main_thread_request();

private:
    void bt_setup();
    void bt_apply_type_request();
    void bt_update_gap();
    void bt_schedule_reconnect(uint32_t delay_ms);
    void bt_try_reconnect();
    void bt_send_now();
    void bt_set_state(BtState state);
    bool bt_have_paired_switch();
    void bt_store_switch(const uint8_t addr[6]);
    void bt_forget_switch();
    void request_main_thread();

    //  ---- 通信タスクと BTstack のタスクの両方から触る ----
    mutable std::mutex m_lock;          //  m_spi・m_pending_state・m_controller を守る
    Ns1Pro::SpiFlash m_spi;
    Ns1Pro::Controller m_controller;
    OemController_State0x30 m_pending_state;
    bool m_state_dirty = false;

    std::atomic<uint32_t> m_type{0};
    std::atomic<BtState> m_state{BtState::STARTING};
    std::atomic<uint8_t> m_player_lights{0};
    std::atomic<bool> m_paired{false};
    std::atomic<bool> m_have_local_mac{false};
    uint8_t m_local_mac[6] = {};
    uint8_t m_switch_addr[6] = {};      //  BTstack のタスクが書き、m_lock の下で読む

    //  通信タスク → BTstack のタスクへの頼みごと
    std::atomic<bool> m_loop_ready{false};          //  btstack_init が済んだ（それまでは頼みごとを積まない）
    std::atomic<bool> m_request_pending{false};
    std::atomic<bool> m_type_request{false};
    std::atomic<uint32_t> m_requested_type{0};
    std::atomic<bool> m_requested_clear{false};
    std::atomic<bool> m_resume_request{false};      //  SUSPENDED 中に PC の入力が来た

    //  ---- BTstack のタスクだけ ----
    bool m_bt_working = false;
    uint16_t m_hid_cid = 0;
    bool m_connecting = false;
    bool m_report_due = false;
    uint8_t m_replies[4][Ns1Pro::INPUT_REPORT_SIZE];
    uint8_t m_reply_count = 0;
    int64_t m_last_report_us = 0;

    //  ---- 診断 ----
    std::atomic<uint32_t> m_connects{0}, m_disconnects{0};
    std::atomic<uint32_t> m_reconnect_attempts{0}, m_reconnect_failures{0};
    std::atomic<uint32_t> m_reports_sent{0}, m_replies_sent{0}, m_replies_dropped{0};
    std::atomic<uint32_t> m_report_gap_max_us{0}, m_report_gaps_over_30ms{0};
    std::atomic<uint8_t> m_last_disconnect_reason{0}, m_last_connect_status{0};
};

}
#endif
