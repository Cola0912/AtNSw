//  使う字だけのフォント（src/core/u8g2_subset）の試験
//  作り物の小さなフォントで形式を確かめ、LovyanGFX があれば本物の IPA ゴシック 16 でも確かめる。
#include <stdio.h>
#include <string.h>
#include <vector>
#include "u8g2_subset.h"

#ifdef HAVE_LGFX_FONT_JAPAN
extern "C" const uint8_t lgfx_font_japan_gothic_16[];
#endif

using namespace AutoNSW;

static int g_fail = 0;
#define CHECK(cond) do{ if (!(cond)){ fprintf(stderr, "NG %s:%d %s\n", __FILE__, __LINE__, #cond); g_fail++; } }while(0)

//  作り物: ヘッダー 23 バイト、ASCII 2 字、Unicode は 2 つの組（「あ」「い」｜「漢」）
static std::vector<uint8_t> make_font(){
    std::vector<uint8_t> f(23, 0);
    //  ASCII: 'A'（中身 3 バイト）、'a'（中身 2 バイト）、終わり
    std::vector<uint8_t> ascii = { 'A', 5, 0x11, 0x22, 0x33, 'a', 4, 0x44, 0x55, 0, 0 };
    f[17] = 0; f[18] = 0;                       //  'A' の位置
    f[19] = 0; f[20] = 5;                       //  'a' の位置
    uint16_t uni = (uint16_t)ascii.size();
    f[21] = (uint8_t)(uni >> 8); f[22] = (uint8_t)uni;
    f.insert(f.end(), ascii.begin(), ascii.end());
    //  索引 2 つ（各 4 バイト）。1 つ目の組は索引の後ろから、2 つ目は 1 つ目の組の後ろから。
    std::vector<uint8_t> g1 = { 0x30, 0x42, 5, 0xA1, 0xA2,   0x30, 0x44, 4, 0xB1 };   //  あ・い
    std::vector<uint8_t> g2 = { 0x6F, 0x22, 6, 0xC1, 0xC2, 0xC3, 0, 0 };               //  漢、終わり
    uint16_t off1 = 8;
    uint16_t off2 = (uint16_t)g1.size();
    std::vector<uint8_t> lut = { (uint8_t)(off1 >> 8), (uint8_t)off1, 0x30, 0x44,
                                 (uint8_t)(off2 >> 8), (uint8_t)off2, 0xFF, 0xFF };
    f.insert(f.end(), lut.begin(), lut.end());
    f.insert(f.end(), g1.begin(), g1.end());
    f.insert(f.end(), g2.begin(), g2.end());
    return f;
}

static bool same_record(const uint8_t* a, const uint8_t* b){
    return a && b && a[2] == b[2] && memcmp(a, b, a[2]) == 0;
}

static void check_against(const uint8_t* source, const char* text){
    U8g2Subset s(source);
    s.ensure(text);
    const char* p = text;
    uint16_t cp;
    while (U8g2Subset::next_codepoint(p, cp)){
        if (cp <= 255){
            continue;
        }
        const uint8_t* orig = U8g2Subset::find_unicode_record(source, cp);
        const uint8_t* sub = U8g2Subset::find_unicode_record(s.data(), cp);
        if (orig){
            CHECK(same_record(orig, sub));
        }else{
            CHECK(sub == nullptr);
        }
    }
    //  ASCII の部分は同じ中身
    size_t ascii_end = 23 + ((source[21] << 8) | source[22]);
    CHECK(memcmp(s.data(), source, ascii_end) == 0);
}

int main(){
    {   //  UTF-8
        const char* p = "aあ漢";
        uint16_t cp;
        CHECK(U8g2Subset::next_codepoint(p, cp) && cp == 'a');
        CHECK(U8g2Subset::next_codepoint(p, cp) && cp == 0x3042);
        CHECK(U8g2Subset::next_codepoint(p, cp) && cp == 0x6F22);
        CHECK(!U8g2Subset::next_codepoint(p, cp));
    }
    {   //  作り物のフォント
        std::vector<uint8_t> f = make_font();
        CHECK(U8g2Subset::find_unicode_record(f.data(), 0x3044) != nullptr);
        CHECK(U8g2Subset::find_unicode_record(f.data(), 0x6F22) != nullptr);
        CHECK(U8g2Subset::find_unicode_record(f.data(), 0x3043) == nullptr);

        U8g2Subset s(f.data());
        CHECK(s.glyph_count() == 0);
        CHECK(U8g2Subset::find_unicode_record(s.data(), 0x3042) == nullptr);
        CHECK(s.ensure("漢あAa"));
        CHECK(s.glyph_count() == 2);
        CHECK(!s.ensure("あ漢"));                  //  揃っていれば作り直さない
        CHECK(!s.ensure("ぃ"));                    //  元に無い字は足さない（覚えておく）
        CHECK(s.missing_count() == 1);
        CHECK(!s.ensure("ぃ") && s.missing_count() == 1);
        check_against(f.data(), "あい漢ぃAa");
        //  大きさ: ヘッダー＋ASCII＋索引 4＋2 件＋終わり 2
        CHECK(s.size() == 23 + 11 + 4 + 5 + 6 + 2);
    }
#ifdef HAVE_LGFX_FONT_JAPAN
    {   //  本物の IPA ゴシック 16
        const char* text = "状態・Switch との接続・スリープ防止・本体・ペアリング待ち・再接続中・操作できる・"
                           "緊急停止中・通信なし（12秒前）・予約入力あり・乱数調整中・解除しますか？・未登録・ぁ😀";
        check_against(lgfx_font_japan_gothic_16, text);
        U8g2Subset s(lgfx_font_japan_gothic_16);
        s.ensure(text);
        printf("  IPA gothic 16: %u glyphs, %u bytes in RAM\n", (unsigned)s.glyph_count(), (unsigned)s.size());
        CHECK(s.size() < 16 * 1024);
    }
#endif
    if (g_fail){
        fprintf(stderr, "test_u8g2_subset: %d failed\n", g_fail);
        return 1;
    }
    printf("test_u8g2_subset: OK\n");
    return 0;
}
