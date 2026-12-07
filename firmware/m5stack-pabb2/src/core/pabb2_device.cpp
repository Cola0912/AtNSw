/*  pabb2_device.cpp — 説明は pabb2_device.h を参照 */

#include <string.h>
#include "Common/PABotBase2/PABotBase2_MessageProtocol.h"
#include "Common/PABotBase2/Controllers/PABotBase2_Controller_NS1_OemController.h"
#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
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
    flush_outbox();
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
        break;
    }

    //  知らない要求・処理できなかった要求。PA は REQUEST_DROPPED を読み飛ばす。
    m_counters.requests_dropped++;
    MessageHeader dropped{sizeof(MessageHeader), PABB2_MESSAGE_OPCODE_REQUEST_DROPPED, id};
    send_raw(&dropped, sizeof(dropped));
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
