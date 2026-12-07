/*  ui_task.cpp — 説明は ui_task.h を参照 */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <memory>
#include <string>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_heap_caps.h"

#include "display_power.h"
#include "u8g2_subset.h"
#include "lcd_m5stack_gray.hpp"
#include "ui_task.h"

extern "C" const uint8_t lgfx_font_japan_gothic_16[];     //  LovyanGFX の IPA ゴシック 16（U8g2 形式）

namespace AutoNSW{

namespace{

using PokemonAutomation::current_time;

//  ---- 色（RGB565） ----
constexpr uint16_t C_BG       = 0x0000;
constexpr uint16_t C_HEADER   = 0x18E3;     //  濃い灰
constexpr uint16_t C_LABEL    = 0x9CD3;     //  灰
constexpr uint16_t C_TEXT     = 0xFFFF;
constexpr uint16_t C_OK       = 0x07E8;     //  緑
constexpr uint16_t C_WARN     = 0xFE60;     //  黄
constexpr uint16_t C_BAD      = 0xF8A2;     //  赤
constexpr uint16_t C_INFO     = 0x5DDF;     //  水色
constexpr uint16_t C_MUTED    = 0x6B4D;
constexpr uint16_t C_STOP_BG  = 0xA000;     //  緊急停止の帯

//  ---- 配置（320×240） ----
constexpr int W = 320;
constexpr int HEADER_H = 28;
constexpr int FOOTER_Y = 214;
constexpr int FOOTER_H = 26;
constexpr int LINE_Y0 = 32;
constexpr int LINE_H = 26;
constexpr int LINES = 7;                    //  32 + 7×26 = 214
constexpr int LABEL_W = 104;

enum Page : int{ PAGE_STATUS, PAGE_SWITCH, PAGE_KEEPALIVE, PAGE_DEVICE, PAGE_COUNT };
const char* const PAGE_TITLES[PAGE_COUNT] = { "状態", "Switch との接続", "スリープ防止", "本体" };

const char* const BT_STATE_TEXT[] = {
    "使わない", "起動中", "ペアリング待ち", "再接続中", "初期化中", "操作できる", "Switch が切断",
};

const char* const INHIBIT_TEXT[] = {
    "無効", "AutoNSW の許可なし", "乱数調整中", "入力を実行中", "予約入力あり", "PC の入力の直後",
    "ペアリング中", "Switch と未接続", "緊急停止中", "安全停止中", "ファーム更新中", "PA などが通信中",
    "このゲームで未許可", "解除直後の待ち",
};

const char* keepalive_mode_text(KeepaliveMode m){
    switch (m){
    case KeepaliveMode::OFF:      return "OFF";
    case KeepaliveMode::AUTO:     return "AUTO";
    case KeepaliveMode::ALWAYS:   return "ALWAYS";
    case KeepaliveMode::RNG_LOCK: return "乱数調整ロック";
    }
    return "?";
}

std::string fmt(const char* f, ...) __attribute__((format(printf, 1, 2)));
std::string fmt(const char* f, ...){
    char buf[96];
    va_list ap;
    va_start(ap, f);
    vsnprintf(buf, sizeof(buf), f, ap);
    va_end(ap);
    return buf;
}

std::string duration_text(int64_t ms){
    if (ms < 0){
        return "—";
    }
    int64_t s = ms / 1000;
    if (s < 60){
        return fmt("%d秒", (int)s);
    }
    if (s < 3600){
        return fmt("%d分%02d秒", (int)(s / 60), (int)(s % 60));
    }
    return fmt("%d時間%02d分", (int)(s / 3600), (int)(s / 60 % 60));
}

std::string mac_text(const uint8_t m[6]){
    return fmt("%02X:%02X:%02X:%02X:%02X:%02X", m[0], m[1], m[2], m[3], m[4], m[5]);
}

int player_number(uint8_t lights){
    //  Switch のランプ: 下位 4 ビットが点灯、上位 4 ビットが点滅
    uint8_t on = lights & 0x0F;
    for (int k = 0; k < 4; k++){
        if (on == (1u << k)){
            return k + 1;
        }
    }
    return 0;
}

struct LineCache{
    std::string label;
    std::string value;
    uint16_t color = 0;
    uint16_t bg = 0;
    bool valid = false;
};


class Ui{
public:
    explicit Ui(UiBridge& bridge)
        : m_bridge(bridge)
        , m_power(current_time())
        , m_line(&m_lcd)
        , m_subset(lgfx_font_japan_gothic_16)
    {}

    void run(){
        m_lcd.init();
        m_lcd.setBrightness(m_power.target_brightness());
        m_lcd.fillScreen(C_BG);
        m_line.setColorDepth(16);
        m_line.createSprite(W, LINE_H);
        m_line.setTextWrap(false);
        warm_up();
        m_bridge.set_ui_ready();

        uint32_t last_render = 0;
        while (true){
            WallClock now = current_time();
            UiButtonEvent e;
            while (m_bridge.pop_event(e)){
                on_button(e, now);
            }
            m_power.tick(now);
            uint8_t brightness = m_power.target_brightness();
            if (brightness != m_brightness){
                if (m_brightness == 0){
                    invalidate();       //  点け直したら全部描く
                }
                m_brightness = brightness;
                m_lcd.setBrightness(brightness);
            }

            uint32_t t = (uint32_t)(xTaskGetTickCount() * portTICK_PERIOD_MS);
            if (m_power.should_render() && (m_dirty || t - last_render >= 200)){
                last_render = t;
                m_dirty = false;
                UiSnapshot s = m_bridge.snapshot();
                if (s.stopped && !m_was_stopped){
                    m_power.on_alert(now);      //  緊急停止で点ける
                }
                m_was_stopped = s.stopped;
                render(s, now);
            }
            vTaskDelay(pdMS_TO_TICKS(20));
        }
    }

private:
    //  使う字だけのフォント（u8g2_subset.h）に、この文字列の字を足してから使う。
    //  元のフォント（フラッシュ）を探すのは新しい字のときだけ。
    void use_text(const std::string& text){
        if (m_subset.ensure(text.c_str()) || !m_font){
            m_font.reset(new lgfx::U8g2font(m_subset.data()));
            m_line.setFont(m_font.get());
        }
    }

    //  起動のとき、どのページも一度描いたことにして字を揃える（Bluetooth を始める前に済ませる）。
    void warm_up(){
        m_dry_run = true;
        for (const char* t : PAGE_TITLES){ use_text(t); }
        for (const char* t : BT_STATE_TEXT){ use_text(t); }
        for (const char* t : INHIBIT_TEXT){ use_text(t); }
        use_text(keepalive_mode_text(KeepaliveMode::RNG_LOCK));
        use_text("（1P）（2P）（3P）（4P）");
        use_text("緊急停止を解除しました解除をやめました確認");
        UiSnapshot s;
        WallClock now = current_time();
        for (int variant = 0; variant < 4; variant++){
            s.stopped = variant & 1;
            strcpy(s.stop_reason, "M5Stack button C");
            s.diag_valid = true;
            s.diag.bt_state = 5;
            s.diag.flags = (variant & 2) ? 0xFF : 0;
            s.diag.input_mode = 0x30;
            s.diag.unknown_subcommands = variant;
            s.diag.reconnect_failures = variant;
            s.diag.report_gaps_over_30ms = variant;
            s.ms_since_pc = (variant & 2) ? 100 : 100000;
            s.extension_active = variant & 1;
            s.running = variant & 2;
            s.keepalive.enabled = variant != 0;
            s.keepalive.mode = (KeepaliveMode)variant;
            s.keepalive.pulse_active = variant == 1;
            s.keepalive.ms_until_next = variant == 2 ? 5000 : -1;
            s.keepalive.auto_permitted = variant & 1;
            s.keepalive.auto_permit_ms_left = variant == 3 ? 4000000 : -1;
            s.keepalive.inhibit = variant ? 0x3FFF : 0;
            s.uptime_ms = 4000000;
            for (int page = 0; page < PAGE_COUNT; page++){
                m_page = page;
                render(s, now);
            }
            render_confirm(s);
        }
        s.ms_since_pc = -1;
        render(s, now);
        m_page = PAGE_STATUS;
        m_dry_run = false;
        invalidate();
    }

    void invalidate(){
        for (auto& l : m_cache){
            l.valid = false;
        }
        m_header_cache.clear();
        m_footer_cache.clear();
        m_dirty = true;
    }

    void on_button(const UiButtonEvent& e, WallClock now){
        int bi = (int)e.button;
        if (e.event == ButtonEvent::PRESS){
            //  押したときは点けるだけ。操作は SHORT・LONG で行う。
            //  消えていたときに押したボタンは、その押し（短押し・長押し）を操作にしない（見えないまま操作しない）。
            //  緊急停止（C）は通信タスクが押した瞬間に済ませている。
            bool emergency = e.button == PhysicalButton::C;
            bool was_off = m_power.state() == DisplayPowerState::OFF;
            m_power.on_button(emergency, now);
            m_press_woke[bi] = was_off;
            m_dirty = true;
            return;
        }
        m_power.on_button(false, now);
        if (m_press_woke[bi]){
            m_press_woke[bi] = false;
            return;
        }

        if (m_confirm_clear){
            if (e.button == PhysicalButton::A && e.event == ButtonEvent::SHORT){
                m_bridge.request_clear_stop();
                m_toast = "緊急停止を解除しました";
            }else if (e.event == ButtonEvent::SHORT){
                m_toast = "解除をやめました";
            }else{
                return;
            }
            m_toast_until = now + std::chrono::milliseconds(2000);
            m_confirm_clear = false;
            invalidate();
            return;
        }

        switch (e.button){
        case PhysicalButton::A:
            if (e.event == ButtonEvent::SHORT){
                m_page = (m_page + 1) % PAGE_COUNT;
                invalidate();
            }
            break;
        case PhysicalButton::B:
            if (e.event == ButtonEvent::SHORT){
                m_page = (m_page + PAGE_COUNT - 1) % PAGE_COUNT;
                invalidate();
            }
            break;
        case PhysicalButton::C:
            if (e.event == ButtonEvent::LONG && e.stopped_at_press){
                m_confirm_clear = true;
                m_confirm_until = now + std::chrono::milliseconds(10000);
                invalidate();
            }
            break;
        }
    }

    //  ---- 描画の部品 ----
    void header(const UiSnapshot& s, const char* title){
        uint16_t bg = s.stopped ? C_STOP_BG : C_HEADER;
        std::string right = s.stopped ? "緊急停止中" : duration_text((int64_t)s.uptime_ms);
        std::string key = std::string(title) + "|" + right + "|" + std::to_string(bg) + "|" + std::to_string(m_page);
        std::string left = fmt("%d/%d %s", m_page + 1, PAGE_COUNT, title);
        if (m_dry_run){
            use_text(left);
            use_text(right);
            return;
        }
        if (key == m_header_cache){
            return;
        }
        m_header_cache = key;
        use_text(left + right);
        m_line.fillScreen(bg);
        m_line.setTextColor(C_TEXT, bg);
        m_line.setTextDatum(lgfx::textdatum_t::middle_left);
        m_line.drawString(left.c_str(), 6, LINE_H / 2);
        m_line.setTextDatum(lgfx::textdatum_t::middle_right);
        m_line.setTextColor(s.stopped ? C_TEXT : C_LABEL, bg);
        m_line.drawString(right.c_str(), W - 6, LINE_H / 2);
        m_line.pushSprite(0, 0);
        m_lcd.fillRect(0, LINE_H, W, HEADER_H - LINE_H + 4, C_BG);
    }

    void footer(const char* a, const char* b, const char* c){
        std::string key = std::string(a) + "|" + b + "|" + c;
        if (m_dry_run){
            use_text(key);
            return;
        }
        if (key == m_footer_cache){
            return;
        }
        m_footer_cache = key;
        use_text(key);
        m_line.fillScreen(C_HEADER);
        m_line.setTextColor(C_TEXT, C_HEADER);
        m_line.setTextDatum(lgfx::textdatum_t::middle_center);
        //  ボタンの真上（A・B・C の位置）
        m_line.drawString(a, 65, LINE_H / 2);
        m_line.drawString(b, 160, LINE_H / 2);
        m_line.drawString(c, 255, LINE_H / 2);
        m_line.pushSprite(0, FOOTER_Y);
    }

    void line(int i, const std::string& label, const std::string& value, uint16_t color = C_TEXT, uint16_t bg = C_BG){
        if (i < 0 || i >= LINES){
            return;
        }
        if (m_dry_run){
            use_text(label);
            use_text(value);
            return;
        }
        LineCache& c = m_cache[i];
        if (c.valid && c.label == label && c.value == value && c.color == color && c.bg == bg){
            return;
        }
        c.label = label;
        c.value = value;
        c.color = color;
        c.bg = bg;
        c.valid = true;
        use_text(label + value);
        m_line.fillScreen(bg);
        m_line.setTextDatum(lgfx::textdatum_t::middle_left);
        if (label.empty()){
            m_line.setTextColor(color, bg);
            m_line.drawString(value.c_str(), 8, LINE_H / 2);
        }else{
            m_line.setTextColor(C_LABEL, bg);
            m_line.drawString(label.c_str(), 8, LINE_H / 2);
            m_line.setTextColor(color, bg);
            m_line.drawString(value.c_str(), LABEL_W, LINE_H / 2);
        }
        m_line.pushSprite(0, LINE_Y0 + i * LINE_H);
    }

    void blank_from(int i){
        for (; i < LINES; i++){
            line(i, "", "");
        }
    }

    //  ---- ページ ----
    void render(const UiSnapshot& s, WallClock now){
        if (m_confirm_clear && now > m_confirm_until){
            m_confirm_clear = false;
            invalidate();
        }
        if (m_confirm_clear){
            render_confirm(s);
            return;
        }
        header(s, PAGE_TITLES[m_page]);
        switch (m_page){
        case PAGE_STATUS:    render_status(s); break;
        case PAGE_SWITCH:    render_switch(s); break;
        case PAGE_KEEPALIVE: render_keepalive(s); break;
        case PAGE_DEVICE:    render_device(s); break;
        }
        //  知らせ（一時的に最後の行に出す）
        if (!m_toast.empty()){
            if (now < m_toast_until){
                line(LINES - 1, "", m_toast, C_INFO);
            }else{
                m_toast.clear();
                m_cache[LINES - 1].valid = false;
            }
        }
        footer("次へ", "前へ", s.stopped ? "長押し:解除" : "緊急停止");
    }

    void render_confirm(const UiSnapshot& s){
        header(s, "確認");
        line(0, "", "");
        line(1, "", "緊急停止を解除しますか？", C_WARN);
        line(2, "", s.stop_reason[0] ? fmt("理由: %s", s.stop_reason) : std::string(), C_LABEL);
        line(3, "", "止める前の予約入力は戻りません。", C_LABEL);
        line(4, "", "再開は PC 側で操作し直してください。", C_LABEL);
        blank_from(5);
        footer("解除する", "やめる", "やめる");
    }

    void bt_line(int i, const UiSnapshot& s){
        uint8_t st = s.diag.bt_state;
        const char* text = st < sizeof(BT_STATE_TEXT) / sizeof(BT_STATE_TEXT[0]) ? BT_STATE_TEXT[st] : "?";
        uint16_t color = C_MUTED;
        switch (st){
        case 5: color = C_OK; break;
        case 2: color = C_INFO; break;
        case 3: case 4: case 1: color = C_WARN; break;
        default: break;
        }
        std::string v = text;
        int p = player_number(s.diag.player_lights);
        if (st == 5 && p > 0){
            v += fmt("（%dP）", p);
        }
        line(i, "Switch", s.diag_valid ? v : "—", color);
    }

    void render_status(const UiSnapshot& s){
        bt_line(0, s);

        //  PC
        std::string pc;
        uint16_t pc_color = C_MUTED;
        if (s.ms_since_pc < 0){
            pc = "未接続";
        }else if (s.ms_since_pc < 5000){
            pc = s.extension_active ? "AutoNSW 通信中" : "通信中（PA など）";
            pc_color = C_OK;
        }else{
            pc = fmt("通信なし（%s前）", duration_text(s.ms_since_pc).c_str());
            pc_color = s.extension_active ? C_WARN : C_MUTED;
        }
        line(1, "PC", pc, pc_color);

        //  入力
        if (s.stopped){
            line(2, "入力", "緊急停止中", C_BAD);
        }else if (s.running || s.queue_size > 0){
            line(2, "入力", fmt("実行中（予約 %u）", (unsigned)s.queue_size), C_OK);
        }else{
            line(2, "入力", "待機", C_TEXT);
        }

        //  スリープ防止
        const KeepaliveStatus& k = s.keepalive;
        std::string ka = keepalive_mode_text(k.mode);
        uint16_t ka_color = k.enabled ? C_TEXT : C_MUTED;
        if (k.enabled){
            if (k.pulse_active){
                ka += "  入力中";
                ka_color = C_OK;
            }else if (k.ms_until_next >= 0){
                ka += "  次まで " + duration_text(k.ms_until_next);
            }else{
                ka += "  休止中";
                ka_color = C_WARN;
            }
        }
        line(3, "スリープ防止", ka, ka_color);

        if (s.diag_valid && s.diag.bt_state == 5){
            uint16_t c = s.diag.report_gaps_over_30ms ? C_WARN : C_TEXT;
            line(4, "送る間隔", fmt("最大 %.1fms・30ms超え %u回",
                s.diag.report_gap_max_us / 1000.0, (unsigned)s.diag.report_gaps_over_30ms), c);
        }else{
            line(4, "送る間隔", "—", C_MUTED);
        }
        line(5, "完了・破棄", fmt("%u・%u", (unsigned)s.finished, (unsigned)s.dropped));
        if (s.stopped && s.stop_reason[0]){
            line(6, "停止の理由", s.stop_reason, C_BAD);
        }else{
            line(6, "", "");
        }
    }

    void render_switch(const UiSnapshot& s){
        const auto& d = s.diag;
        bt_line(0, s);
        if (!s.diag_valid){
            blank_from(1);
            return;
        }
        line(1, "ペアリング", (d.flags & Ext::DiagFlag::PAIRED) ? "済み" : "なし",
            (d.flags & Ext::DiagFlag::PAIRED) ? C_TEXT : C_WARN);
        const char* mode = d.input_mode == 0x30 ? "標準（0x30）" : d.input_mode == 0x31 ? "NFC/IR（0x31）"
            : d.input_mode == 0x3F ? "簡易（0x3F）" : "未設定";
        line(2, "入力の形式", fmt("%s・ランプ %02X", mode, d.player_lights));
        line(3, "接続・切断", fmt("%u・%u（理由 %02X）", (unsigned)d.connects, (unsigned)d.disconnects, d.last_disconnect_reason));
        line(4, "再接続", fmt("%u 回（失敗 %u）", (unsigned)d.reconnect_attempts, (unsigned)d.reconnect_failures),
            d.reconnect_failures ? C_WARN : C_TEXT);
        line(5, "送った数", fmt("0x30 %u・0x21 %u", (unsigned)d.input_reports, (unsigned)d.replies_sent));
        line(6, "未知の要求", d.unknown_subcommands ? fmt("%u（最後 %02X）", (unsigned)d.unknown_subcommands, d.last_unknown_subcommand)
            : std::string("0"), d.unknown_subcommands ? C_WARN : C_TEXT);
    }

    void render_keepalive(const UiSnapshot& s){
        const KeepaliveStatus& k = s.keepalive;
        line(0, "モード", keepalive_mode_text(k.mode), k.enabled ? C_OK : C_MUTED);
        line(1, "次の入力", k.enabled ? (k.ms_until_next >= 0 ? duration_text(k.ms_until_next) + "後" : std::string("休止中")) : std::string("—"));
        line(2, "回数", fmt("%u（譲った %u）", (unsigned)k.pulses, (unsigned)k.pulses_aborted));
        line(3, "AUTO の許可", k.auto_permitted
            ? (k.auto_permit_ms_left >= 0 ? "あり（残り " + duration_text(k.auto_permit_ms_left) + "）" : std::string("あり"))
            : std::string("なし"));
        //  出さない理由（多いときは 3 つまで）
        int row = 4;
        int shown = 0;
        for (int b = 0; b < (int)(sizeof(INHIBIT_TEXT) / sizeof(INHIBIT_TEXT[0])) && row < LINES; b++){
            if (k.inhibit & (1u << b)){
                line(row++, shown == 0 ? "止めている理由" : "", INHIBIT_TEXT[b], C_WARN);
                shown++;
            }
        }
        if (shown == 0 && row < LINES){
            line(row++, "止めている理由", "なし", C_OK);
        }
        blank_from(row);
    }

    void render_device(const UiSnapshot& s){
        line(0, "ファーム", fmt("AutoNSW %u", (unsigned)s.firmware_version));
        line(1, "本体の MAC", mac_text(s.local_mac));
        static const uint8_t ZERO[6] = {};
        line(2, "Switch", memcmp(s.switch_addr, ZERO, 6) ? mac_text(s.switch_addr) : std::string("未登録"));
        line(3, "メモリ", fmt("空き %uKB（最小 %uKB）", (unsigned)(s.diag.free_heap / 1024), (unsigned)(s.diag.min_free_heap / 1024)));
        line(4, "PC の受信", fmt("%u（不正 %u）", (unsigned)s.messages_received, (unsigned)s.messages_invalid));
        line(5, "拡張", s.extension_active ? "AutoNSW と取り決め済み" : "なし", s.extension_active ? C_OK : C_MUTED);
        line(6, "起動から", duration_text((int64_t)s.uptime_ms));
    }

private:
    UiBridge& m_bridge;
    DisplayPower m_power;
    LcdM5StackGray m_lcd;
    lgfx::LGFX_Sprite m_line;
    U8g2Subset m_subset;
    std::unique_ptr<lgfx::U8g2font> m_font;
    bool m_dry_run = false;
    LineCache m_cache[LINES];
    std::string m_header_cache;
    std::string m_footer_cache;
    uint8_t m_brightness = 255;
    bool m_dirty = true;
    bool m_was_stopped = false;
    int m_page = PAGE_STATUS;
    bool m_confirm_clear = false;
    bool m_press_woke[3] = {};
    WallClock m_confirm_until{};
    std::string m_toast;
    WallClock m_toast_until{};
};

void ui_task_entry(void* arg){
    static Ui* ui = new Ui(*(UiBridge*)arg);
    ui->run();
}

}

void start_ui_task(UiBridge& bridge){
    //  コア 1、通信タスクより低い優先度。LovyanGFX の文字の描画は少しスタックを使う。
    xTaskCreatePinnedToCore(ui_task_entry, "ui", 8192, &bridge, 2, nullptr, 1);
}

}
