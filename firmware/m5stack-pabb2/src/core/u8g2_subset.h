/*  u8g2_subset.h — U8g2 形式の大きなフォントから、使う字だけを RAM に写した小さなフォントを作る
 *
 *  なぜ: LovyanGFX の日本語フォント（IPA ゴシック、U8g2 形式）は、字を探すときにフラッシュ上の表を先頭から順に読む。
 *  ページを描き直すと数 MB を読むことになり、フラッシュの読み出しを待つ間、もう一方のコア（Bluetooth）まで止まって
 *  入力レポートの間隔が 80ms まで乱れた（2026-12-07 の実機）。使う字だけの小さなフォントを RAM に置けば、
 *  探すのは RAM の中だけになる。
 *
 *  作り（U8g2 のフォントの形式。LovyanGFX の U8g2font::getGlyph と同じ読み方）:
 *    [0..22]   ヘッダー（そのまま写す。21・22 バイト目が Unicode の部分の位置で、ASCII の部分を丸ごと写すので変わらない）
 *    [23..]    ASCII（0〜255）の字（そのまま写す。終わりの印を含む）
 *    Unicode   索引 1 つ（次の字までの距離 4、この組の最後の字 0xFFFF）→ 字の並び → 終わりの印 0x0000
 *  字の 1 件: 字の番号 2 バイト（上位が先）、件の長さ 1 バイト、字の中身。中身はヘッダーの値だけで読めるので、そのまま写せる。
 *
 *  ESP-IDF・LovyanGFX に依らない（ホストで試験する）。
 */
#ifndef AutoNSW_U8g2Subset_H
#define AutoNSW_U8g2Subset_H

#include <stddef.h>
#include <stdint.h>
#include <vector>

namespace AutoNSW{

class U8g2Subset{
public:
    explicit U8g2Subset(const uint8_t* source);

    //  文字列（UTF-8）の字が揃っているようにする。足したら true（data() の場所が変わることがある）。
    bool ensure(const char* utf8);
    bool ensure_codepoint(uint16_t codepoint);

    //  今の小さなフォント（U8g2 形式）
    const uint8_t* data() const{ return m_buffer.data(); }
    size_t size() const{ return m_buffer.size(); }
    size_t glyph_count() const{ return m_glyphs.size(); }
    size_t missing_count() const{ return m_missing.size(); }

    //  U8g2 のフォントから字の件を探す（件の先頭＝字の番号の位置を返す。無ければ nullptr）。
    //  LovyanGFX の U8g2font::getGlyph と同じ探し方（あちらは件の先頭から 3 バイト先を返す）。
    static const uint8_t* find_unicode_record(const uint8_t* font, uint16_t codepoint);

    //  UTF-8 を 1 字ずつ読む（LovyanGFX と同じく 16 ビットまで）。読んだら true。
    static bool next_codepoint(const char*& p, uint16_t& out);

private:
    void rebuild();

private:
    const uint8_t* m_source;
    std::vector<uint16_t> m_glyphs;         //  写した字（昇順）
    std::vector<const uint8_t*> m_records;  //  元のフォントの件の先頭（m_glyphs と同じ並び）
    std::vector<uint16_t> m_missing;        //  元のフォントにも無かった字（何度も探さないため）
    std::vector<uint8_t> m_buffer;
};

}
#endif
