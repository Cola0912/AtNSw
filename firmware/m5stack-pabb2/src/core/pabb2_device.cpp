/*  pabb2_device.cpp — 説明は pabb2_device.h を参照 */

#include <stdint.h>
#include <string.h>
#include "Common/PABotBase2/PABotBase2_MessageProtocol.h"
#include "Common/PABotBase2/Controllers/PABotBase2_Controller_NS1_OemController.h"
#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
#include "autonsw_ext_protocol.h"
#include "pabb2_device.h"

namespace AutoNSW{

using namespace PokemonAutomation::PABotBase2;
using PokemonAutomation::NintendoSwitch::OemController_State0x30;
using PokemonAutomation::NintendoSwitch::OemController_State0x30_NEUTRAL_STATE;

static const uint32_t SUPPORTED_CONTROLLERS[] = {
    PABB_CID_NintendoSwitch_WirelessProController,
};

PABotBase2Device::PABotBase2Device(
    ReliableStreamConnectionFW& connection,
    ControllerBackend& backend,
    const DeviceIdentity& identity
)
    : m_connection(connection)
    , m_backend(backend)
    , m_identity(identity)
    , m_queue(backend, *this)
    , m_keepalive(backend)
{
    connection.add_reset_listener(*this);
}

void PABotBase2Device::on_session_reset() noexcept{
    //  通信層の受信処理の中から呼ばれるので、印だけ付けて process() で片付ける。
    m_reset_pending = true;
}

void PABotBase2Device::process(WallClock now){
    if (m_reset_pending){
        m_reset_pending = false;
        m_rx_size = 0;
        m_outbox_size = 0;
        m_extension_active = false;     //  取り決めはセッションごと
        m_queue.on_session_reset(now);
        m_keepalive.on_session_lost();  //  AUTO の許可もセッションごと
    }

    size_t packets = m_connection.packets_received();
    if (packets != m_packets_seen){
        m_packets_seen = packets;
        m_has_pc_packet = true;
        m_last_pc_packet = now;
    }

    //  受信: 組み立て直されたストリームを読み、完全なメッセージを順に処理する。
    while (true){
        if (m_rx_size < RX_BUFFER){
            m_rx_size += m_connection.reliable_recv(m_rx + m_rx_size, RX_BUFFER - m_rx_size);
        }
        if (m_rx_size < sizeof(MessageHeader)){
            break;
        }
        uint16_t bytes;
        memcpy(&bytes, m_rx, sizeof(bytes));
        if (bytes < sizeof(MessageHeader) || bytes > RX_BUFFER){
            //  ストリームが壊れた。PC は ASK_RESET で張り直す（PC 側も同じ扱い）。
            m_counters.messages_invalid++;
            m_rx_size = 0;
            break;
        }
        if (m_rx_size < bytes){
            break;
        }
        m_counters.messages_received++;
        m_counters.last_message_time = now;
        handle_message(m_rx, bytes, now);
        memmove(m_rx, m_rx + bytes, m_rx_size - bytes);
        m_rx_size -= bytes;
    }

    m_queue.tick(now);
    m_keepalive.tick(now, keepalive_conditions(now));
    flush_outbox();
}

KeepaliveConditions PABotBase2Device::keepalive_conditions(WallClock now) const{
    KeepaliveConditions c;
    OemController_Status st = m_backend.status();
    c.bt_connected = (st.status & 0x03) == 0x03;    //  接続済みかつ操作可能
    c.bt_pairing = m_backend.pairing_in_progress();
    c.command_running = m_queue.running();
    c.queue_not_empty = m_queue.size() > 0;
    c.emergency_stop = m_queue.stopped();
    c.safety_inhibit = m_safety_inhibit;
    c.firmware_updating = m_firmware_updating;
    c.extension_active = m_extension_active;
    c.pc_traffic_recent = m_has_pc_packet
        && now - m_last_pc_packet < PokemonAutomation::milliseconds_to_duration(m_keepalive.settings().pc_idle_release_ms);
    return c;
}

void PABotBase2Device::handle_message(const uint8_t* msg, size_t bytes, WallClock now){
    MessageHeader header;
    memcpy(&header, msg, sizeof(header));
    const uint8_t id = header.id;

    switch (header.opcode){
    //  ---- 機器の情報 ----
    case PABB2_MESSAGE_OPCODE_PROTOCOL_VERSION:
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, PABB2_MESSAGE_PROTOCOL_VERSION);
        return;
    case PABB2_MESSAGE_OPCODE_FIRMWARE_VERSION:
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, m_identity.firmware_version);
        return;
    case PABB2_MESSAGE_OPCODE_DEVICE_IDENTIFIER:
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, m_identity.program_id);
        return;
    case PABB2_MESSAGE_OPCODE_DEVICE_NAME:
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, m_identity.name, strlen(m_identity.name));
        return;
    case PABB2_MESSAGE_OPCODE_CONTROLLER_LIST:
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, SUPPORTED_CONTROLLERS, sizeof(SUPPORTED_CONTROLLERS));
        return;
    case PABB2_MESSAGE_OPCODE_SET_LOGGING_FLAG:
        if (bytes >= sizeof(Message_u32)){
            memcpy(&m_logging_flag, msg + sizeof(MessageHeader), sizeof(uint32_t));
        }
        return;     //  応答なし（PC は send_request_with_no_response で送る）
    case PABB2_MESSAGE_OPCODE_CQ_CAPACITY:
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, (uint32_t)CommandQueue::CAPACITY);
        return;

    //  ---- コントローラーの状態と種別 ----
    case PABB2_MESSAGE_OPCODE_REQUEST_STATUS:{
        OemController_Status status = m_backend.status();
        send_u32_data(PABB2_MESSAGE_OPCODE_RET_U32_DATA, id, m_backend.controller_type(), &status, sizeof(status));
        return;
    }
    case PABB2_MESSAGE_OPCODE_READ_CONTROLLER_MODE:
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, m_backend.controller_type());
        return;
    case PABB2_MESSAGE_OPCODE_CHANGE_CONTROLLER_MODE:
    case PABB2_MESSAGE_OPCODE_RESET_TO_CONTROLLER:{
        if (bytes < sizeof(Message_u32)){
            m_counters.messages_invalid++;
            return;
        }
        uint32_t type;
        memcpy(&type, msg + sizeof(MessageHeader), sizeof(type));
        bool supported = type == PABB_CID_NONE;
        for (uint32_t t : SUPPORTED_CONTROLLERS){
            supported |= t == type;
        }
        if (!supported){
            m_counters.messages_invalid++;
            return;     //  応答なしの要求なので、対応しない種別は無視する
        }
        m_queue.cancel(now);
        m_backend.set_controller_type(type, header.opcode == PABB2_MESSAGE_OPCODE_RESET_TO_CONTROLLER);
        return;
    }
    case PABB2_MESSAGE_OPCODE_CONTROLLER_MAC_ADDRESS:{
        uint8_t mac[6];
        m_backend.controller_mac(mac);
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, mac, sizeof(mac));
        return;
    }
    case PABB2_MESSAGE_OPCODE_PAIRED_MAC_ADDRESS:{
        OemController_Status status = m_backend.status();
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, status.paired_mac_address, sizeof(status.paired_mac_address));
        return;
    }

    //  ---- コマンドキュー ----
    case PABB2_MESSAGE_OPCODE_CQ_CANCEL:
        m_keepalive.on_pc_input(now);
        m_queue.cancel(now);
        return;
    case PABB2_MESSAGE_OPCODE_CQ_REPLACE_ON_NEXT:
        m_queue.replace_on_next();
        return;
    case PABB2_MESSAGE_CMD_NS1_OEM_CONTROLLER_BUTTONS:{
        if (bytes != sizeof(Message_Command_NS1_OemController_Buttons)){
            m_counters.messages_invalid++;
            return;
        }
        Message_Command_NS1_OemController_Buttons cmd;
        memcpy(&cmd, msg, sizeof(cmd));
        OemController_State0x30 state = OemController_State0x30_NEUTRAL_STATE;
        state.buttons = cmd.buttons;
        m_keepalive.on_pc_input(now);   //  スリープ防止の入力より先に、PC の入力を通す
        m_queue.push(id, cmd.milliseconds, state, now);
        return;
    }
    case PABB2_MESSAGE_CMD_NS1_OEM_CONTROLLER_FULL_STATE:{
        if (bytes != sizeof(Message_Command_NS1_OemController_FullState)){
            m_counters.messages_invalid++;
            return;
        }
        Message_Command_NS1_OemController_FullState cmd;
        memcpy(&cmd, msg, sizeof(cmd));
        m_keepalive.on_pc_input(now);
        m_queue.push(id, cmd.milliseconds, cmd.state, now);
        return;
    }

    //  ---- 模倣しているコントローラーの SPI ----
    case PABB2_MESSAGE_REQ_NS1_OEM_CONTROLLER_READ_SPI:{
        Message_NS1_OemController_Spi req;
        if (bytes != sizeof(req)){
            break;
        }
        memcpy(&req, msg, sizeof(req));
        uint8_t data[64];
        if (req.bytes > sizeof(data) || !m_backend.read_spi(req.address, req.bytes, data)){
            break;
        }
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, data, req.bytes);
        return;
    }
    case PABB2_MESSAGE_REQ_NS1_OEM_CONTROLLER_WRITE_SPI:{
        Message_NS1_OemController_Spi req;
        if (bytes < sizeof(req)){
            m_counters.messages_invalid++;
            return;
        }
        memcpy(&req, msg, sizeof(req));
        if (bytes != sizeof(req) + req.bytes){
            m_counters.messages_invalid++;
            return;
        }
        m_backend.write_spi(req.address, req.bytes, msg + sizeof(req));
        //  PA は応答を待たずに送る（try_set... の reliable_send_all_or_nothing）。
        return;
    }

    default:
        if (header.opcode >= Ext::OPCODE_FIRST && header.opcode <= Ext::OPCODE_LAST
            && handle_extension(msg, bytes, now)
        ){
            return;
        }
        break;
    }

    //  知らない要求・処理できなかった要求。PA は REQUEST_DROPPED を読み飛ばす。
    m_counters.requests_dropped++;
    MessageHeader dropped{sizeof(MessageHeader), PABB2_MESSAGE_OPCODE_REQUEST_DROPPED, id};
    send_raw(&dropped, sizeof(dropped));
}

//  ---- 拡張（autonsw_ext_protocol.h）----

static void settings_to_wire(const KeepaliveSettings& s, Ext::KeepaliveSettingsWire& w){
    memset(&w, 0, sizeof(w));
    w.interval_ms = s.interval_ms;
    w.hold_ms = s.hold_ms;
    w.tilt = s.tilt;
    w.stick = (uint8_t)s.stick;
    w.direction = (uint8_t)s.direction;
    w.input_allowed = s.input_allowed ? 1 : 0;
    w.allow_during_safety_stop = s.allow_during_safety_stop ? 1 : 0;
    w.pc_idle_release_ms = s.pc_idle_release_ms;
    w.recent_input_guard_ms = s.recent_input_guard_ms;
    w.settle_ms = s.settle_ms;
    memcpy(w.profile, s.profile, sizeof(w.profile));
}
static void wire_to_settings(const Ext::KeepaliveSettingsWire& w, KeepaliveSettings& s){
    s.interval_ms = w.interval_ms;
    s.hold_ms = w.hold_ms;
    s.tilt = w.tilt;
    s.stick = (KeepaliveStick)w.stick;
    s.direction = (KeepaliveDirection)w.direction;
    s.input_allowed = w.input_allowed != 0;
    s.allow_during_safety_stop = w.allow_during_safety_stop != 0;
    s.pc_idle_release_ms = w.pc_idle_release_ms;
    s.recent_input_guard_ms = w.recent_input_guard_ms;
    s.settle_ms = w.settle_ms;
    memcpy(s.profile, w.profile, sizeof(s.profile));
    s.profile[sizeof(s.profile) - 1] = '\0';
}
static int32_t clamp_i32(int64_t v){
    if (v > INT32_MAX) return INT32_MAX;
    if (v < INT32_MIN) return INT32_MIN;
    return (int32_t)v;
}

bool PABotBase2Device::handle_extension(const uint8_t* msg, size_t bytes, WallClock now){
    MessageHeader header;
    memcpy(&header, msg, sizeof(header));
    const uint8_t id = header.id;

    if (header.opcode == Ext::OPCODE_HELLO){
        Ext::Hello hello;
        if (bytes != sizeof(hello)){
            return false;
        }
        memcpy(&hello, msg, sizeof(hello));
        if (memcmp(hello.magic, Ext::MAGIC, sizeof(Ext::MAGIC)) != 0
            || hello.client_version / 100 != Ext::PROTOCOL_VERSION / 100
        ){
            return false;   //  印や版が合わなければ、標準どおり REQUEST_DROPPED
        }
        m_extension_active = true;
        Ext::HelloResponse r{Ext::PROTOCOL_VERSION, Ext::CAP_KEEPALIVE | Ext::CAP_DIAGNOSTICS};
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, &r, sizeof(r));
        return true;
    }

    //  取り決めの前は、拡張の要求をすべて標準の REQUEST_DROPPED で返す。
    if (!m_extension_active){
        return false;
    }

    switch (header.opcode){
    case Ext::OPCODE_GET_DIAGNOSTICS:{
        if (bytes != sizeof(MessageHeader)){
            return false;
        }
        uint8_t buffer[sizeof(Ext::ControllerDiagnosticsWire)];
        size_t n = m_backend.diagnostics(buffer, sizeof(buffer));
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, buffer, n);
        return true;
    }
    case Ext::OPCODE_KEEPALIVE_GET_STATUS:{
        if (bytes != sizeof(MessageHeader)){
            return false;
        }
        KeepaliveStatus s = m_keepalive.status(now);
        KeepaliveConditions c = keepalive_conditions(now);
        Ext::KeepaliveStatusWire w{};
        w.mode = (uint8_t)s.mode;
        w.mode_before_lock = (uint8_t)s.mode_before_lock;
        w.flags = (s.enabled ? Ext::StatusFlag::ENABLED : 0)
            | (s.pulse_active ? Ext::StatusFlag::PULSE_ACTIVE : 0)
            | (s.auto_permitted ? Ext::StatusFlag::AUTO_PERMITTED : 0)
            | (c.bt_connected ? Ext::StatusFlag::BT_CONNECTED : 0)
            | (c.extension_active ? Ext::StatusFlag::EXTENSION_ACTIVE : 0)
            | (c.emergency_stop ? Ext::StatusFlag::EMERGENCY_STOP : 0);
        w.inhibit = s.inhibit;
        w.pulses = s.pulses;
        w.pulses_aborted = s.pulses_aborted;
        w.ms_since_last_pulse = clamp_i32(s.ms_since_last_pulse);
        w.ms_since_last_activity = clamp_i32(s.ms_since_last_activity);
        w.ms_until_next = clamp_i32(s.ms_until_next);
        w.auto_permit_ms_left = clamp_i32(s.auto_permit_ms_left);
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, &w, sizeof(w));
        return true;
    }
    case Ext::OPCODE_KEEPALIVE_GET_SETTINGS:{
        if (bytes != sizeof(MessageHeader)){
            return false;
        }
        Ext::KeepaliveSettingsWire w;
        settings_to_wire(m_keepalive.settings(), w);
        send_data(PABB2_MESSAGE_OPCODE_RET_DATA, id, &w, sizeof(w));
        return true;
    }
    case Ext::OPCODE_KEEPALIVE_SET_SETTINGS:{
        if (bytes != sizeof(MessageHeader) + sizeof(Ext::KeepaliveSettingsWire)){
            return false;
        }
        Ext::KeepaliveSettingsWire w;
        memcpy(&w, msg + sizeof(MessageHeader), sizeof(w));
        KeepaliveSettings s;
        wire_to_settings(w, s);
        bool exact = m_keepalive.set_settings(s, now);
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, exact ? Ext::RESULT_OK : Ext::RESULT_CLAMPED);
        return true;
    }
    case Ext::OPCODE_KEEPALIVE_SET_MODE:{
        Ext::SetMode req;
        if (bytes != sizeof(req)){
            return false;
        }
        memcpy(&req, msg, sizeof(req));
        uint32_t result;
        if (req.mode > (uint8_t)KeepaliveMode::RNG_LOCK){
            result = Ext::RESULT_INVALID;
        }else if (m_keepalive.mode() == KeepaliveMode::RNG_LOCK && req.mode != (uint8_t)KeepaliveMode::RNG_LOCK){
            result = Ext::RESULT_RNG_LOCKED;
        }else if (req.mode == (uint8_t)KeepaliveMode::ALWAYS && !(req.flags & 1)){
            result = Ext::RESULT_NEEDS_USER_EXPLICIT;
        }else{
            result = m_keepalive.set_mode((KeepaliveMode)req.mode, (req.flags & 1) != 0, now)
                ? Ext::RESULT_OK : Ext::RESULT_INVALID;
        }
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, result);
        return true;
    }
    case Ext::OPCODE_KEEPALIVE_RNG_LOCK:{
        Ext::RngLock req;
        if (bytes != sizeof(req)){
            return false;
        }
        memcpy(&req, msg, sizeof(req));
        uint32_t result = Ext::RESULT_OK;
        switch (req.action){
        case 1: m_keepalive.lock_rng(now); break;
        case 0: m_keepalive.unlock_rng(true, now); break;
        case 2: m_keepalive.unlock_rng(false, now); break;
        default: result = Ext::RESULT_INVALID;
        }
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, result);
        return true;
    }
    case Ext::OPCODE_KEEPALIVE_AUTO_PERMIT:{
        Ext::AutoPermit req;
        if (bytes != sizeof(req)){
            return false;
        }
        memcpy(&req, msg, sizeof(req));
        if (req.permit){
            m_keepalive.permit_auto(req.lease_ms, now);
        }else{
            m_keepalive.revoke_auto();
        }
        send_u32(PABB2_MESSAGE_OPCODE_RET_U32, id, Ext::RESULT_OK);
        return true;
    }
    default:
        return false;
    }
}

//  ---- コマンドキューからの通知 ----

void PABotBase2Device::on_command_finished(uint8_t id, uint32_t device_timestamp){
    send_u32(PABB2_MESSAGE_OPCODE_CQ_COMMAND_FINISHED, id, device_timestamp);
}
void PABotBase2Device::on_command_dropped(uint8_t id){
    if (!m_extension_active){
        //  PA はこの通知を処理しない（受信処理が途中で止まる）ので送らない。
        //  PA 側はキューが一杯になると待つ。利用者が PA のプログラムを止めると
        //  CQ_CANCEL が届き、PA 側の待ちも消える。
        return;
    }
    MessageHeader msg{sizeof(MessageHeader), PABB2_MESSAGE_OPCODE_CQ_COMMAND_DROPPED, id};
    send_raw(&msg, sizeof(msg));
}
void PABotBase2Device::on_stop_changed(bool stopped, const char* reason){
    //  PC への停止の通知は拡張の取り決めが済んでいるときだけ（Phase 6 で定義する）。
    (void)stopped;
    (void)reason;
}

void PABotBase2Device::notify_console_disconnect(uint32_t reason){
    send_u32(PABB2_MESSAGE_OPCODE_CONSOLE_DISCONNECT, 0, reason);
}
void PABotBase2Device::notify_player_lights(uint8_t lights){
    MessageHeader h{sizeof(MessageHeader) + 1, PABB2_MESSAGE_INFO_NS1_OEM_CONTROLLER_PLAYER_LIGHTS, 0};
    uint8_t msg[sizeof(MessageHeader) + 1];
    memcpy(msg, &h, sizeof(h));
    msg[sizeof(h)] = lights;
    send_raw(msg, sizeof(msg));
}

//  ---- 送信 ----

void PABotBase2Device::send_ret(uint8_t id){
    MessageHeader msg{sizeof(MessageHeader), PABB2_MESSAGE_OPCODE_RET, id};
    send_raw(&msg, sizeof(msg));
}
void PABotBase2Device::send_u32(uint8_t opcode, uint8_t id, uint32_t value){
    Message_u32 msg;
    msg.message_bytes = sizeof(msg);
    msg.opcode = opcode;
    msg.id = id;
    msg.data = value;
    send_raw(&msg, sizeof(msg));
}
void PABotBase2Device::send_data(uint8_t opcode, uint8_t id, const void* data, size_t bytes){
    uint8_t buf[sizeof(MessageHeader) + 64];
    if (bytes > 64){
        bytes = 64;
    }
    MessageHeader h{(uint16_t)(sizeof(MessageHeader) + bytes), opcode, id};
    memcpy(buf, &h, sizeof(h));
    memcpy(buf + sizeof(h), data, bytes);
    send_raw(buf, sizeof(h) + bytes);
}
void PABotBase2Device::send_u32_data(uint8_t opcode, uint8_t id, uint32_t value, const void* data, size_t bytes){
    uint8_t buf[sizeof(Message_u32) + 64];
    if (bytes > 64){
        bytes = 64;
    }
    Message_u32 h;
    h.message_bytes = (uint16_t)(sizeof(Message_u32) + bytes);
    h.opcode = opcode;
    h.id = id;
    h.data = value;
    memcpy(buf, &h, sizeof(h));
    memcpy(buf + sizeof(h), data, bytes);
    send_raw(buf, sizeof(h) + bytes);
}

void PABotBase2Device::send_raw(const void* msg, size_t bytes){
    //  先に後回しのものがあれば、順番を守るため後ろに積む。
    if (m_outbox_size == 0 && m_connection.reliable_send_all_or_nothing(msg, bytes)){
        return;
    }
    m_counters.sends_deferred++;
    if (m_outbox_size + bytes > OUTBOX_BYTES){
        //  ここまで溜まるのは PC が長く応答していないとき。古い順は保てないので捨てる。
        //  PC は ASK_RESET で張り直す。
        m_outbox_size = 0;
        return;
    }
    memcpy(m_outbox + m_outbox_size, msg, bytes);
    m_outbox_size += bytes;
}

void PABotBase2Device::flush_outbox(){
    size_t pos = 0;
    while (pos < m_outbox_size){
        uint16_t bytes;
        memcpy(&bytes, m_outbox + pos, sizeof(bytes));
        if (!m_connection.reliable_send_all_or_nothing(m_outbox + pos, bytes)){
            break;
        }
        pos += bytes;
    }
    if (pos > 0){
        memmove(m_outbox, m_outbox + pos, m_outbox_size - pos);
        m_outbox_size -= pos;
    }
}

}
