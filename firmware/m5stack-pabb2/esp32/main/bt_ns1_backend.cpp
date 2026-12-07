/*  bt_ns1_backend.cpp — 説明は bt_ns1_backend.h を参照
 *
 *  BTstack（BlueKitchen GmbH）の API を使う。BTstack のライセンスは個人の非商用の利用に限る（第 4 条）。
 *  AutoNSW は非公開の個人用で、配布しない（docs/phase0_調査報告.md の 4 章）。
 */
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"

#include "btstack.h"
#include "btstack_port_esp32.h"
#include "btstack_run_loop.h"
#include "btstack_tlv.h"

#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
#include "autonsw_ext_protocol.h"
#include "bt_ns1_backend.h"

namespace AutoNSW{

using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;

namespace{

constexpr const char* TAG = "autonsw_bt";     //  調査用の版だけ出る

constexpr uint32_t tag32(char a, char b, char c, char d){
    return ((uint32_t)(uint8_t)a << 24) | ((uint32_t)(uint8_t)b << 16) | ((uint32_t)(uint8_t)c << 8) | (uint32_t)(uint8_t)d;
}
//  TLV（NVS）に置くもの。BTstack の自分のタグ（'B'… のリンクキー、'SM'… など）と重ならない名前にする。
constexpr uint32_t TAG_SWITCH_ADDR      = tag32('A', 'N', 'S', 'W');
constexpr uint32_t TAG_CONTROLLER_TYPE  = tag32('A', 'N', 'C', 'T');

//  つなぎに行く間隔（失敗したら少しずつ延ばす）
constexpr uint32_t RECONNECT_FIRST_MS   = 500;
constexpr uint32_t RECONNECT_RETRY_MS   = 3000;

BtNs1Backend* g_self = nullptr;     //  BTstack の C の呼び戻しから戻るため（1 つしか作らない）

btstack_packet_callback_registration_t g_hci_registration;
btstack_timer_source_t g_report_timer;
btstack_timer_source_t g_reconnect_timer;
btstack_context_callback_registration_t g_main_thread_request;

uint8_t g_hid_service_buffer[512];
uint8_t g_device_id_buffer[100];

void hci_packet_entry(uint8_t packet_type, uint16_t channel, uint8_t* packet, uint16_t size){
    g_self->on_hci_packet(packet_type, channel, packet, size);
}
void report_data_entry(uint16_t cid, hid_report_type_t report_type, uint16_t report_id, int size, uint8_t* report){
    g_self->on_report_data(cid, (uint8_t)report_type, report_id, size, report);
}
void report_timer_entry(btstack_timer_source_t*){
    g_self->on_report_timer();
}
void reconnect_timer_entry(btstack_timer_source_t*){
    g_self->on_reconnect_timer();
}
void main_thread_entry(void*){
    g_self->on_main_thread_request();
}
void bt_task_entry(void*){
    g_self->bt_task_main();
}

uint32_t now_ms(){
    return btstack_run_loop_get_time_ms();
}

}


BtNs1Backend::BtNs1Backend()
    : m_controller(m_spi)
    , m_pending_state(OemController_State0x30_NEUTRAL_STATE)
{
    g_self = this;
}

void BtNs1Backend::start(){
    //  BTstack はコア 0 で動かす（PC との通信はコア 1）。Bluetooth のコントローラーもコア 0。
    xTaskCreatePinnedToCore(bt_task_entry, "btstack", 8192, nullptr, configMAX_PRIORITIES - 4, nullptr, 0);
}


//  ============================================================ 通信タスクから

void BtNs1Backend::set_controller_type(uint32_t type, bool clear_settings){
    if (type != PABB_CID_NONE && type != PABB_CID_NintendoSwitch_WirelessProController){
        return;     //  pabb2_device が対応している種類だけを渡してくる
    }
    m_type.store(type);
    m_requested_type.store(type);
    if (clear_settings){
        m_requested_clear.store(true);
    }
    m_type_request.store(true);
    request_main_thread();
}

void BtNs1Backend::apply_state(const OemController_State0x30& state){
    {
        std::lock_guard<std::mutex> lg(m_lock);
        m_pending_state = state;
        m_state_dirty = true;
    }
    //  Switch の求めで切断していたら、PC が入力を始めたのを合図につなぎ直す
    if (m_state.load() == BtState::SUSPENDED){
        m_resume_request.store(true);
        request_main_thread();
    }
}

OemController_Status BtNs1Backend::status() const{
    OemController_Status s{};
    BtState st = m_state.load();
    bool connected = st == BtState::HANDSHAKE || st == BtState::READY;
    bool ready = st == BtState::READY;
    s.status = (connected ? 1 : 0) | (ready ? 2 : 0) | (m_paired.load() ? 4 : 0);
    s.player_lights = m_player_lights.load();
    std::lock_guard<std::mutex> lg(m_lock);
    memcpy(s.paired_mac_address, m_switch_addr, 6);
    return s;
}

void BtNs1Backend::controller_mac(uint8_t out[6]) const{
    std::lock_guard<std::mutex> lg(m_lock);
    memcpy(out, m_local_mac, 6);
}

bool BtNs1Backend::read_spi(uint32_t address, uint8_t bytes, uint8_t* out) const{
    std::lock_guard<std::mutex> lg(m_lock);
    m_spi.read(address, bytes, out);
    return true;
}

bool BtNs1Backend::write_spi(uint32_t address, uint8_t bytes, const uint8_t* data){
    std::lock_guard<std::mutex> lg(m_lock);
    return m_spi.write(address, bytes, data);
}

size_t BtNs1Backend::diagnostics(uint8_t* out, size_t max_bytes) const{
    Ext::ControllerDiagnosticsWire w{};
    if (max_bytes < sizeof(w)){
        return 0;
    }
    w.bt_state = (uint8_t)m_state.load();
    w.player_lights = m_player_lights.load();
    {
        std::lock_guard<std::mutex> lg(m_lock);
        const auto& c = m_controller.counters();
        w.input_mode = (uint8_t)m_controller.input_mode();
        w.flags = (m_controller.imu_enabled() ? Ext::DiagFlag::IMU_ENABLED : 0)
            | (m_controller.vibration_enabled() ? Ext::DiagFlag::VIBRATION_ENABLED : 0)
            | (m_controller.device_info_queried() ? Ext::DiagFlag::DEVICE_INFO : 0);
        w.subcommands = c.subcommands;
        w.unknown_subcommands = c.unknown_subcommands;
        w.last_unknown_subcommand = c.last_unknown_subcommand;
    }
    w.flags |= (m_state.load() == BtState::WAITING_PAIR ? Ext::DiagFlag::DISCOVERABLE : 0)
        | (m_paired.load() ? Ext::DiagFlag::PAIRED : 0);
    w.connects = m_connects.load();
    w.disconnects = m_disconnects.load();
    w.reconnect_attempts = m_reconnect_attempts.load();
    w.reconnect_failures = m_reconnect_failures.load();
    w.input_reports = m_reports_sent.load();
    w.replies_sent = m_replies_sent.load();
    w.replies_dropped = m_replies_dropped.load();
    w.last_disconnect_reason = m_last_disconnect_reason.load();
    w.last_connect_status = m_last_connect_status.load();
    w.report_gap_max_us = m_report_gap_max_us.load();
    w.report_gaps_over_30ms = m_report_gaps_over_30ms.load();
    w.uptime_ms = (uint32_t)(esp_timer_get_time() / 1000);
    w.free_heap = (uint32_t)heap_caps_get_free_size(MALLOC_CAP_DEFAULT);
    w.min_free_heap = (uint32_t)heap_caps_get_minimum_free_size(MALLOC_CAP_DEFAULT);
    memcpy(out, &w, sizeof(w));
    return sizeof(w);
}

void BtNs1Backend::request_main_thread(){
    //  BTstack の実行ループができる前は積めない。頼みごとの旗は残り、起動が済んだとき（HCI_STATE_WORKING）にまとめて反映される。
    if (!m_loop_ready.load()){
        return;
    }
    //  同じ登録を二重に積まない（BTstack の決まり）。取り出した側で false に戻す。
    bool expected = false;
    if (m_request_pending.compare_exchange_strong(expected, true)){
        g_main_thread_request.callback = main_thread_entry;
        g_main_thread_request.context = nullptr;
        btstack_run_loop_execute_on_main_thread(&g_main_thread_request);
    }
}


//  ============================================================ BTstack のタスク

void BtNs1Backend::bt_task_main(){
    ESP_LOGI(TAG, "btstack_init");
    btstack_init();     //  VHCI・TLV（NVS）・リンクキーの保存先
    m_loop_ready.store(true);
    ESP_LOGI(TAG, "bt_setup");
    bt_setup();
    ESP_LOGI(TAG, "run loop");
    btstack_run_loop_execute();     //  戻らない
}

void BtNs1Backend::bt_setup(){
    gap_set_class_of_device(Ns1Pro::CLASS_OF_DEVICE);
    gap_set_local_name(Ns1Pro::DEVICE_NAME);
    gap_set_default_link_policy_settings(LM_LINK_POLICY_ENABLE_ROLE_SWITCH | LM_LINK_POLICY_ENABLE_SNIFF_MODE);
    gap_set_allow_role_switch(true);
    gap_ssp_set_io_capability(SSP_IO_CAPABILITY_NO_INPUT_NO_OUTPUT);
    gap_ssp_set_authentication_requirement(SSP_IO_AUTHREQ_MITM_PROTECTION_NOT_REQUIRED_GENERAL_BONDING);
    gap_discoverable_control(0);
    gap_connectable_control(0);

    l2cap_init();
    sdp_init();

    //  HID の SDP 記録（nxbt の switch-controller.xml と同じ値）
    memset(g_hid_service_buffer, 0, sizeof(g_hid_service_buffer));
    hid_sdp_record_t params = {};
    params.hid_device_subclass = 0x08;      //  ゲームパッド
    params.hid_country_code = 0x21;
    params.hid_virtual_cable = 1;
    params.hid_remote_wake = 1;
    params.hid_reconnect_initiate = 1;
    params.hid_normally_connectable = false;
    params.hid_boot_device = false;
    params.hid_ssr_host_max_latency = 0xFFFF;
    params.hid_ssr_host_min_timeout = 0xFFFF;
    params.hid_supervision_timeout = 0x0C80;
    params.hid_descriptor = Ns1Pro::HID_DESCRIPTOR;
    params.hid_descriptor_size = (uint16_t)Ns1Pro::HID_DESCRIPTOR_SIZE;
    params.device_name = "Wireless Gamepad";
    hid_create_sdp_record(g_hid_service_buffer, sdp_create_service_record_handle(), &params);
    sdp_register_service(g_hid_service_buffer);

    //  Device ID（Nintendo の USB の VID・Pro コントローラーの PID）
    device_id_create_sdp_record(
        g_device_id_buffer, sdp_create_service_record_handle(),
        DEVICE_ID_VENDOR_ID_SOURCE_USB, Ns1Pro::USB_VENDOR_ID, Ns1Pro::USB_PRODUCT_ID, 0x0001
    );
    sdp_register_service(g_device_id_buffer);

    hid_device_init(false, (uint16_t)Ns1Pro::HID_DESCRIPTOR_SIZE, Ns1Pro::HID_DESCRIPTOR);
    //  Switch の出力レポートは記述子の 48 バイトより短いことがあるので、短いものも受け取る
    hid_device_accept_truncated_hid_reports(true);
    hid_device_register_packet_handler(hci_packet_entry);
    hid_device_register_report_data_callback(report_data_entry);

    g_hci_registration.callback = hci_packet_entry;
    hci_add_event_handler(&g_hci_registration);

    btstack_run_loop_set_timer_handler(&g_report_timer, report_timer_entry);
    btstack_run_loop_set_timer_handler(&g_reconnect_timer, reconnect_timer_entry);

    hci_power_control(HCI_POWER_ON);
}

void BtNs1Backend::bt_set_state(BtState state){
    ESP_LOGI(TAG, "state %u -> %u", (unsigned)m_state.load(), (unsigned)state);
    m_state.store(state);
}

bool BtNs1Backend::bt_have_paired_switch(){
    uint8_t addr[6];
    {
        std::lock_guard<std::mutex> lg(m_lock);
        memcpy(addr, m_switch_addr, 6);
    }
    static const uint8_t ZERO[6] = {};
    if (memcmp(addr, ZERO, 6) == 0){
        m_paired.store(false);
        return false;
    }
    //  覚えた Switch のアドレスがあれば「ペアリング済み」とする。
    //  Switch はボンディングを求めないので、BTstack はリンクキーを保存しない（2026-12-07 の実機）。
    //  つなぐときに Switch が認証を求めれば、入出力なしの SSP でその場で鍵を作り直す。
    m_paired.store(true);
    return true;
}

void BtNs1Backend::bt_store_switch(const uint8_t addr[6]){
    {
        std::lock_guard<std::mutex> lg(m_lock);
        memcpy(m_switch_addr, addr, 6);
    }
    const btstack_tlv_t* tlv = nullptr;
    void* context = nullptr;
    btstack_tlv_get_instance(&tlv, &context);
    if (tlv){
        uint8_t stored[6];
        if (tlv->get_tag(context, TAG_SWITCH_ADDR, stored, 6) != 6 || memcmp(stored, addr, 6) != 0){
            tlv->store_tag(context, TAG_SWITCH_ADDR, addr, 6);
        }
    }
}

void BtNs1Backend::bt_forget_switch(){
    gap_delete_all_link_keys();
    {
        std::lock_guard<std::mutex> lg(m_lock);
        memset(m_switch_addr, 0, 6);
    }
    const btstack_tlv_t* tlv = nullptr;
    void* context = nullptr;
    btstack_tlv_get_instance(&tlv, &context);
    if (tlv){
        tlv->delete_tag(context, TAG_SWITCH_ADDR);
    }
    m_paired.store(false);
}

void BtNs1Backend::on_main_thread_request(){
    m_request_pending.store(false);
    if (!m_bt_working){
        return;     //  起動が済んだら（HCI_STATE_WORKING）まとめて反映する
    }
    if (m_type_request.exchange(false)){
        bt_apply_type_request();
    }
    if (m_resume_request.exchange(false) && m_state.load() == BtState::SUSPENDED){
        bt_set_state(BtState::RECONNECTING);
        bt_update_gap();
        bt_schedule_reconnect(0);
    }
}

void BtNs1Backend::bt_apply_type_request(){
    uint32_t type = m_requested_type.load();
    bool clear = m_requested_clear.exchange(false);

    //  種類を覚える（電源を入れ直しても同じ動きをするため）
    const btstack_tlv_t* tlv = nullptr;
    void* context = nullptr;
    btstack_tlv_get_instance(&tlv, &context);
    if (tlv){
        uint32_t stored = 0;
        if (tlv->get_tag(context, TAG_CONTROLLER_TYPE, (uint8_t*)&stored, 4) != 4 || stored != type){
            tlv->store_tag(context, TAG_CONTROLLER_TYPE, (const uint8_t*)&type, 4);
        }
    }

    if (clear || type == PABB_CID_NONE){
        if (m_hid_cid != 0){
            hid_device_disconnect(m_hid_cid);
        }
        btstack_run_loop_remove_timer(&g_reconnect_timer);
        m_connecting = false;
    }
    if (clear){
        bt_forget_switch();     //  ペアリングをやり直す（PA の Reset Ctrl. を Shift を押しながら）
    }
    if (type == PABB_CID_NONE){
        bt_set_state(BtState::OFF);
        bt_update_gap();
        return;
    }
    //  Pro コントローラー
    if (m_hid_cid != 0){
        return;     //  つながっている
    }
    if (bt_have_paired_switch()){
        bt_set_state(BtState::RECONNECTING);
        bt_update_gap();
        bt_schedule_reconnect(RECONNECT_FIRST_MS);
    }else{
        bt_set_state(BtState::WAITING_PAIR);
        bt_update_gap();
    }
}

void BtNs1Backend::bt_update_gap(){
    BtState st = m_state.load();
    //  見つけてもらう（inquiry に答える）のはペアリング待ちのときだけ。
    //  Switch からの接続は、種類が Pro コントローラーでつながっていない間は受け付ける。
    gap_discoverable_control(st == BtState::WAITING_PAIR ? 1 : 0);
    gap_connectable_control(st == BtState::WAITING_PAIR || st == BtState::RECONNECTING ? 1 : 0);
}

void BtNs1Backend::bt_schedule_reconnect(uint32_t delay_ms){
    btstack_run_loop_remove_timer(&g_reconnect_timer);
    btstack_run_loop_set_timer(&g_reconnect_timer, delay_ms);
    btstack_run_loop_add_timer(&g_reconnect_timer);
}

void BtNs1Backend::on_reconnect_timer(){
    bt_try_reconnect();
}

void BtNs1Backend::bt_try_reconnect(){
    if (m_state.load() != BtState::RECONNECTING || m_hid_cid != 0 || m_connecting){
        return;
    }
    if (!bt_have_paired_switch()){
        bt_set_state(BtState::WAITING_PAIR);
        bt_update_gap();
        return;
    }
    uint8_t addr[6];
    {
        std::lock_guard<std::mutex> lg(m_lock);
        memcpy(addr, m_switch_addr, 6);
    }
    uint16_t cid = 0;
    m_reconnect_attempts++;
    uint8_t status = hid_device_connect(addr, &cid);
    if (status == ERROR_CODE_SUCCESS){
        m_connecting = true;    //  結果は HID_SUBEVENT_CONNECTION_OPENED で来る
    }else{
        m_reconnect_failures++;
        m_last_connect_status.store(status);
        bt_schedule_reconnect(RECONNECT_RETRY_MS);
    }
}

void BtNs1Backend::on_hci_packet(uint8_t packet_type, uint16_t channel, uint8_t* packet, uint16_t size){
    (void)channel;
    (void)size;
    if (packet_type != HCI_EVENT_PACKET){
        return;
    }
    bd_addr_t addr;
    switch (hci_event_packet_get_type(packet)){
    case BTSTACK_EVENT_STATE:{
        if (btstack_event_state_get_state(packet) != HCI_STATE_WORKING || m_bt_working){
            return;
        }
        m_bt_working = true;
        ESP_LOGI(TAG, "HCI working");
        {
            std::lock_guard<std::mutex> lg(m_lock);
            gap_local_bd_addr(m_local_mac);
            m_controller.set_mac(m_local_mac);
        }
        m_have_local_mac.store(true);

        //  覚えている Switch と種類を読み出す
        const btstack_tlv_t* tlv = nullptr;
        void* context = nullptr;
        btstack_tlv_get_instance(&tlv, &context);
        uint32_t type = PABB_CID_NONE;
        if (tlv){
            uint8_t stored[6];
            if (tlv->get_tag(context, TAG_SWITCH_ADDR, stored, 6) == 6){
                std::lock_guard<std::mutex> lg(m_lock);
                memcpy(m_switch_addr, stored, 6);
            }
            uint32_t t = 0;
            if (tlv->get_tag(context, TAG_CONTROLLER_TYPE, (uint8_t*)&t, 4) == 4){
                type = t;
            }
        }
        bt_have_paired_switch();
        //  起動中に PC から種類を設定されていたら、そちらを使う
        if (!m_type_request.exchange(false)){
            if (type != PABB_CID_NintendoSwitch_WirelessProController){
                type = PABB_CID_NONE;
            }
            m_type.store(type);
            m_requested_type.store(type);
        }
        bt_apply_type_request();
        m_resume_request.store(false);      //  起動の直後は SUSPENDED ではない
        return;
    }

    case HCI_EVENT_USER_CONFIRMATION_REQUEST:
        //  入出力のない機器として、確認なしで受け入れる（Pro コントローラーと同じ）
        hci_event_user_confirmation_request_get_bd_addr(packet, addr);
        gap_ssp_confirmation_response(addr);
        return;

    case HCI_EVENT_PIN_CODE_REQUEST:
        hci_event_pin_code_request_get_bd_addr(packet, addr);
        gap_pin_code_response(addr, "0000");
        return;

    case HCI_EVENT_LINK_KEY_NOTIFICATION:
        //  新しいリンクキーを BTstack が保存した（ペアリングが済んだ）
        bt_have_paired_switch();
        return;

    case HCI_EVENT_DISCONNECTION_COMPLETE:
        ESP_LOGI(TAG, "disconnect reason 0x%02x", hci_event_disconnection_complete_get_reason(packet));
        m_last_disconnect_reason.store(hci_event_disconnection_complete_get_reason(packet));
        return;

    case HCI_EVENT_HID_META:
        break;

    default:
        return;
    }

    switch (hci_event_hid_meta_get_subevent_code(packet)){
    case HID_SUBEVENT_CONNECTION_OPENED:{
        uint8_t status = hid_subevent_connection_opened_get_status(packet);
        ESP_LOGI(TAG, "HID opened status 0x%02x", status);
        m_connecting = false;
        m_last_connect_status.store(status);
        if (status != ERROR_CODE_SUCCESS){
            m_reconnect_failures++;
            if (m_state.load() == BtState::RECONNECTING){
                bt_schedule_reconnect(RECONNECT_RETRY_MS);
            }
            return;
        }
        if (m_type.load() != PABB_CID_NintendoSwitch_WirelessProController){
            hid_device_disconnect(hid_subevent_connection_opened_get_hid_cid(packet));
            return;
        }
        m_hid_cid = hid_subevent_connection_opened_get_hid_cid(packet);
        hid_subevent_connection_opened_get_bd_addr(packet, addr);
        bt_store_switch(addr);
        bt_have_paired_switch();    //  ペアリングの直後はここで「ペアリング済み」になる
        m_connects++;
        btstack_run_loop_remove_timer(&g_reconnect_timer);
        {
            std::lock_guard<std::mutex> lg(m_lock);
            m_controller.reset_session();
        }
        m_reply_count = 0;
        m_last_report_us = 0;
        m_player_lights.store(0);
        bt_set_state(BtState::HANDSHAKE);
        bt_update_gap();
        //  つながったらすぐに 1 つ送って、Switch の要求を促す（nxbt と同じ）
        m_report_due = true;
        hid_device_request_can_send_now_event(m_hid_cid);
        btstack_run_loop_remove_timer(&g_report_timer);
        btstack_run_loop_set_timer(&g_report_timer, Ns1Pro::Controller::INTERVAL_BEFORE_FIRST_REQUEST_MS);
        btstack_run_loop_add_timer(&g_report_timer);
        return;
    }

    case HID_SUBEVENT_CONNECTION_CLOSED:{
        m_hid_cid = 0;
        m_connecting = false;
        m_disconnects++;
        btstack_run_loop_remove_timer(&g_report_timer);
        m_player_lights.store(0);
        bool switch_asked = false;
        {
            std::lock_guard<std::mutex> lg(m_lock);
            switch_asked = m_controller.take_hci_request() == Ns1Pro::HciRequest::DISCONNECT;
        }
        bt_have_paired_switch();
        if (m_type.load() != PABB_CID_NintendoSwitch_WirelessProController){
            bt_set_state(BtState::OFF);
        }else if (switch_asked || m_state.load() == BtState::SUSPENDED){
            //  Switch がスリープなどで切った。自分からつなぎ直すと Switch を起こしかねないので、PC の入力を待つ。
            bt_set_state(BtState::SUSPENDED);
        }else if (m_paired.load()){
            bt_set_state(BtState::RECONNECTING);
            bt_schedule_reconnect(RECONNECT_FIRST_MS);
        }else{
            bt_set_state(BtState::WAITING_PAIR);
        }
        bt_update_gap();
        return;
    }

    case HID_SUBEVENT_CAN_SEND_NOW:
        bt_send_now();
        return;

    default:
        return;
    }
}

void BtNs1Backend::on_report_data(uint16_t cid, uint8_t report_type, uint16_t report_id, int size, uint8_t* report){
    if (cid != m_hid_cid || report_type != HID_REPORT_TYPE_OUTPUT || size < 0){
        return;
    }
    uint8_t reply[Ns1Pro::INPUT_REPORT_SIZE];
    size_t n;
    bool ready;
    uint8_t lights;
    {
        std::lock_guard<std::mutex> lg(m_lock);
        if (m_state_dirty){
            m_controller.set_state(m_pending_state);    //  応答（0x21）にも今の入力を入れる
            m_state_dirty = false;
        }
        //  0x06（切断）の求めは Controller に残り、応答を送った後で bt_send_now が取り出す
        n = m_controller.on_output_report((uint8_t)report_id, report, (size_t)size, now_ms(), reply);
        ready = m_controller.ready();
        lights = m_controller.player_lights();
    }
    m_player_lights.store(lights);
    BtState st = m_state.load();
    if (ready && st == BtState::HANDSHAKE){
        bt_set_state(BtState::READY);
        m_last_report_us = 0;
    }
    if (n == 0){
        return;
    }
    if (m_reply_count < 4){
        memcpy(m_replies[m_reply_count++], reply, sizeof(reply));
    }else{
        m_replies_dropped++;
    }
    hid_device_request_can_send_now_event(m_hid_cid);
}

void BtNs1Backend::on_report_timer(){
    if (m_hid_cid == 0){
        return;
    }
    uint32_t interval;
    {
        std::lock_guard<std::mutex> lg(m_lock);
        interval = m_controller.report_interval_ms();
    }
    btstack_run_loop_set_timer(&g_report_timer, interval);
    btstack_run_loop_add_timer(&g_report_timer);
    m_report_due = true;
    hid_device_request_can_send_now_event(m_hid_cid);
}

void BtNs1Backend::bt_send_now(){
    if (m_hid_cid == 0){
        return;
    }
    uint8_t message[1 + Ns1Pro::INPUT_REPORT_SIZE];
    message[0] = 0xA1;      //  HID の DATA | INPUT

    if (m_reply_count > 0){
        //  サブコマンドの応答（0x21）を先に。応答にも今の入力が入っている。
        memcpy(message + 1, m_replies[0], Ns1Pro::INPUT_REPORT_SIZE);
        m_reply_count--;
        memmove(m_replies[0], m_replies[1], (size_t)m_reply_count * Ns1Pro::INPUT_REPORT_SIZE);
        hid_device_send_interrupt_message(m_hid_cid, message, sizeof(message));
        m_replies_sent++;
        if (m_reply_count > 0 || m_report_due){
            hid_device_request_can_send_now_event(m_hid_cid);
        }
        //  0x06（切断）の応答を送ったら、こちらから切る
        Ns1Pro::HciRequest pending;
        {
            std::lock_guard<std::mutex> lg(m_lock);
            pending = m_controller.take_hci_request();
        }
        if (pending == Ns1Pro::HciRequest::DISCONNECT){
            bt_set_state(BtState::SUSPENDED);
            hid_device_disconnect(m_hid_cid);
        }
        return;
    }

    if (!m_report_due){
        return;
    }
    m_report_due = false;
    {
        std::lock_guard<std::mutex> lg(m_lock);
        if (m_state_dirty){
            m_controller.set_state(m_pending_state);
            m_state_dirty = false;
        }
        m_controller.build_input_report(now_ms(), message + 1);
    }
    hid_device_send_interrupt_message(m_hid_cid, message, sizeof(message));
    m_reports_sent++;

    //  READY の間の送る間隔を測る（時間精度の確かめ用）
    int64_t t = esp_timer_get_time();
    if (m_state.load() == BtState::READY){
        if (m_last_report_us != 0){
            uint32_t gap = (uint32_t)(t - m_last_report_us);
            if (gap > m_report_gap_max_us.load()){
                m_report_gap_max_us.store(gap);
            }
            if (gap > 30000){
                m_report_gaps_over_30ms++;
            }
        }
        m_last_report_us = t;
    }
}

}
