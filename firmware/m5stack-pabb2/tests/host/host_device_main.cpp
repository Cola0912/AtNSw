/*  host_device_main.cpp — ホストで動かす PABotBase2 デバイスの模擬（試験用）
 *
 *  実機の UART の代わりに 127.0.0.1 の TCP で PC 側とつなぎ、Switch の代わりに
 *  SimBackend が受け取った入力の状態を時刻つきでファイルに書く。
 *  通信層（PA の MIT ソース）・メッセージ層・コマンドキューは実機と同じコードを使う。
 *
 *  使い方: pabb2_host_device <port> <state_log_path> [estop_after_commands]
 *    estop_after_commands を与えると、その数のコマンドを受けたあとで緊急停止する（試験用）。
 *  PC（TCP の接続）がいない間も動き続ける（スリープ防止の ALWAYS の試験のため）。
 */
#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
typedef int socklen_t;
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
#define closesocket close
typedef int SOCKET;
#define INVALID_SOCKET (-1)
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <atomic>
#include <thread>

#include "Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.h"
#include "Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h"
#include "pabb2_device.h"

using namespace PokemonAutomation;
using namespace AutoNSW;

//  ---- 実機の UART の代わり ----
//  UART は PC が開いていなくても存在し、デバイスは PC の有無に関係なく動き続ける。
//  これに合わせ、PC（TCP の接続）がいない間は受信が空になるだけで、送信は捨てる。
//  実機と同じく、デバイスからは PC がポートを閉じたことは分からない（ログにだけ残す）。
class UartLikeTcp : public UnreliableStreamConnectionPolling{
public:
    UartLikeTcp(SOCKET listener, FILE* log) : m_listener(listener), m_log(log){}

    size_t unreliable_send(const void* data, size_t bytes) noexcept override{
        if (m_client == INVALID_SOCKET){
            return bytes;   //  誰も聞いていない UART へ書いたのと同じ
        }
        const char* p = (const char*)data;
        size_t left = bytes;
        while (left > 0){
            int n = ::send(m_client, p, (int)left, 0);
            if (n <= 0){
                drop_client();
                return bytes;
            }
            p += n;
            left -= (size_t)n;
        }
        return bytes;
    }
    size_t unreliable_recv(void* data, size_t max_bytes, const WallDuration& timeout) noexcept override{
        if (max_bytes == 0){
            return 0;
        }
        SOCKET s = m_client != INVALID_SOCKET ? m_client : m_listener;
        fd_set set;
        FD_ZERO(&set);
        FD_SET(s, &set);
        auto us = std::chrono::duration_cast<std::chrono::microseconds>(timeout).count();
        timeval tv;
        tv.tv_sec = (long)(us / 1000000);
        tv.tv_usec = (long)(us % 1000000);
        int r = select((int)s + 1, &set, nullptr, nullptr, &tv);
        if (r <= 0){
            return 0;
        }
        if (m_client == INVALID_SOCKET){
            m_client = accept(m_listener, nullptr, nullptr);
            if (m_client != INVALID_SOCKET){
                int nodelay = 1;
                setsockopt(m_client, IPPROTO_TCP, 1 /* TCP_NODELAY */, (const char*)&nodelay, sizeof(nodelay));
                fprintf(m_log, "CONNECT %u\n", CommandQueue::device_timestamp(current_time()));
                fflush(m_log);
            }
            return 0;
        }
        int n = ::recv(m_client, (char*)data, (int)max_bytes, 0);
        if (n <= 0){
            drop_client();
            return 0;
        }
        return (size_t)n;
    }

private:
    void drop_client(){
        closesocket(m_client);
        m_client = INVALID_SOCKET;
        fprintf(m_log, "DISCONNECT %u\n", CommandQueue::device_timestamp(current_time()));
        fflush(m_log);
    }

    SOCKET m_listener;
    SOCKET m_client = INVALID_SOCKET;
    FILE* m_log;
};

//  ---- Switch の代わり ----
class SimBackend : public ControllerBackend{
public:
    explicit SimBackend(FILE* log) : m_log(log){
        memset(m_spi, 0xff, sizeof(m_spi));
        //  0x6050: 本体色・ボタン色・左右グリップ色（模擬の値）
        const uint8_t colors[12] = {0x32,0x32,0x32, 0xff,0xff,0xff, 0x1e,0x0a,0x0a, 0x0a,0x1e,0x0a};
        memcpy(m_spi + 0x6050, colors, sizeof(colors));
    }

    uint32_t controller_type() const override{ return m_type; }
    void set_controller_type(uint32_t type, bool clear_settings) override{
        m_type = type;
        if (clear_settings){
            m_paired = false;
        }
        fprintf(m_log, "TYPE %u 0x%x clear=%d\n", ms(), type, clear_settings ? 1 : 0);
        fflush(m_log);
    }
    void apply_state(const OemController_State0x30& state) override{
        const auto& b = state.buttons;
        fprintf(
            m_log, "STATE %u %02x%02x%02x %02x%02x%02x %02x%02x%02x\n", ms(),
            b.button3, b.button4, b.button5,
            b.left_joystick[0], b.left_joystick[1], b.left_joystick[2],
            b.right_joystick[0], b.right_joystick[1], b.right_joystick[2]
        );
        fflush(m_log);
    }
    OemController_Status status() const override{
        OemController_Status s{};
        bool active = m_type != PABB_CID_NONE;
        s.status = (active ? 1 : 0) | (active ? 2 : 0) | (m_paired ? 4 : 0);
        s.player_lights = active ? 0x01 : 0x00;
        const uint8_t mac[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0x01};    //  模擬（ローカル管理アドレス）
        memcpy(s.paired_mac_address, mac, 6);
        return s;
    }
    void controller_mac(uint8_t out[6]) const override{
        const uint8_t mac[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0x02};
        memcpy(out, mac, 6);
    }
    bool read_spi(uint32_t address, uint8_t bytes, uint8_t* out) const override{
        if (address + bytes > sizeof(m_spi)){
            return false;
        }
        memcpy(out, m_spi + address, bytes);
        return true;
    }
    bool write_spi(uint32_t address, uint8_t bytes, const uint8_t* data) override{
        if (address + bytes > sizeof(m_spi)){
            return false;
        }
        memcpy(m_spi + address, data, bytes);
        return true;
    }

    static uint32_t ms(){ return CommandQueue::device_timestamp(current_time()); }

private:
    FILE* m_log;
    uint32_t m_type = PABB_CID_NONE;
    bool m_paired = true;
    uint8_t m_spi[0x8000];
};

int main(int argc, char** argv){
    if (argc < 3){
        fprintf(stderr, "usage: %s <port> <state_log_path> [estop_after_commands]\n", argv[0]);
        return 2;
    }
    int port = atoi(argv[1]);
    FILE* log = fopen(argv[2], "w");
    if (!log){
        fprintf(stderr, "cannot open %s\n", argv[2]);
        return 2;
    }
    long estop_after = argc >= 4 ? atol(argv[3]) : -1;

#ifdef _WIN32
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
#endif
    SOCKET listener = socket(AF_INET, SOCK_STREAM, 0);
    int yes = 1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, (const char*)&yes, sizeof(yes));
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);     //  127.0.0.1 だけで待つ
    if (bind(listener, (sockaddr*)&addr, sizeof(addr)) != 0 || listen(listener, 1) != 0){
        fprintf(stderr, "bind/listen failed on 127.0.0.1:%d\n", port);
        return 1;
    }
    printf("READY %d\n", port);
    fflush(stdout);

    SimBackend backend(log);
    const DeviceIdentity identity{
        2026120700,                 //  AutoNSW 独自ファームの版（日付＋連番）
        PABB_PID_UNSPECIFIED,       //  公式の ESP32 の ID (0x10) を名乗らない
        "AutoNSW-M5Stack-PABB2 (host-sim)",
    };

    //  実機と同じく、通信層・メッセージ層・スリープ防止は起動から終わりまで 1 つだけ。
    //  PC が開き直したときは、PC が送る ASK_RESET でセッションが張り直される。
    UartLikeTcp stream(listener, log);
    PABotBase2::ReliableStreamConnectionFW connection(stream);
    PABotBase2Device device(connection, backend, identity);

    while (true){
        connection.run_recv_events(milliseconds_to_duration(1));
        connection.run_send_events(milliseconds_to_duration(0));
        WallClock now = current_time();
        device.process(now);
        if (estop_after >= 0 && !device.command_queue().stopped()
            && (long)(device.command_queue().finished_count() + device.command_queue().size()) >= estop_after
        ){
            device.command_queue().emergency_stop("test: estop_after_commands", now);
            fprintf(log, "ESTOP %u\n", SimBackend::ms());
            fflush(log);
        }
    }
    return 0;
}
