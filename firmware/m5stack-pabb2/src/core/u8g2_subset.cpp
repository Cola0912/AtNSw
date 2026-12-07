/*  u8g2_subset.cpp — 説明は u8g2_subset.h を参照 */
#include <algorithm>
#include "u8g2_subset.h"

namespace AutoNSW{

namespace{

constexpr size_t HEADER_SIZE = 23;

uint16_t be16(const uint8_t* p){
    return (uint16_t)((p[0] << 8) | p[1]);
}

}

U8g2Subset::U8g2Subset(const uint8_t* source)
    : m_source(source)
{
    rebuild();
}

const uint8_t* U8g2Subset::find_unicode_record(const uint8_t* font, uint16_t codepoint){
    if (codepoint <= 255){
        return nullptr;     //  ASCII の部分は丸ごと写すので探さない
    }
    const uint8_t* p = font + HEADER_SIZE + be16(font + 21);
    const uint8_t* lut = p;
    uint16_t e;
    do{
        p += be16(lut);
        e = be16(lut + 2);
        lut += 4;
    }while (e < codepoint);
    for (; (e = be16(p)) != 0; p += p[2]){
        if (e == codepoint){
            return p;
        }
    }
    return nullptr;
}

bool U8g2Subset::next_codepoint(const char*& p, uint16_t& out){
    const uint8_t* s = (const uint8_t*)p;
    uint8_t c = s[0];
    if (c == 0){
        return false;
    }
    if (c < 0x80){
        out = c;
        p += 1;
    }else if ((c & 0xE0) == 0xC0 && s[1]){
        out = (uint16_t)(((c & 0x1F) << 6) | (s[1] & 0x3F));
        p += 2;
    }else if ((c & 0xF0) == 0xE0 && s[1] && s[2]){
        out = (uint16_t)(((c & 0x0F) << 12) | ((s[1] & 0x3F) << 6) | (s[2] & 0x3F));
        p += 3;
    }else{
        //  4 バイトの字（16 ビットに入らない）や壊れた並びは飛ばす
        out = 0;
        p += 1;
        while ((*(const uint8_t*)p & 0xC0) == 0x80){
            p++;
        }
    }
    return true;
}

bool U8g2Subset::ensure_codepoint(uint16_t codepoint){
    if (codepoint <= 255){
        return false;
    }
    auto it = std::lower_bound(m_glyphs.begin(), m_glyphs.end(), codepoint);
    if (it != m_glyphs.end() && *it == codepoint){
        return false;
    }
    if (std::find(m_missing.begin(), m_missing.end(), codepoint) != m_missing.end()){
        return false;
    }
    const uint8_t* record = find_unicode_record(m_source, codepoint);
    if (record == nullptr){
        m_missing.push_back(codepoint);
        return false;
    }
    size_t index = (size_t)(it - m_glyphs.begin());
    m_glyphs.insert(it, codepoint);
    m_records.insert(m_records.begin() + (ptrdiff_t)index, record);
    return true;
}

bool U8g2Subset::ensure(const char* utf8){
    bool added = false;
    uint16_t cp;
    while (next_codepoint(utf8, cp)){
        added |= ensure_codepoint(cp);
    }
    if (added){
        rebuild();
    }
    return added;
}

void U8g2Subset::rebuild(){
    size_t ascii_end = HEADER_SIZE + be16(m_source + 21);
    size_t bytes = ascii_end + 4 + 2;
    for (const uint8_t* r : m_records){
        bytes += r[2];
    }
    std::vector<uint8_t> b;
    b.reserve(bytes);
    b.insert(b.end(), m_source, m_source + ascii_end);
    //  索引 1 つ: 字の並びは 4 バイト先から、この組の最後の字は 0xFFFF（すべての字がこの組に入る）
    b.push_back(0x00);
    b.push_back(0x04);
    b.push_back(0xFF);
    b.push_back(0xFF);
    for (const uint8_t* r : m_records){
        b.insert(b.end(), r, r + r[2]);
    }
    b.push_back(0x00);
    b.push_back(0x00);
    m_buffer.swap(b);
}

}
