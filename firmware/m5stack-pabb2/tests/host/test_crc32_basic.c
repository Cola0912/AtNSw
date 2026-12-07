/*  test_crc32_basic.c — ESP32 で使う汎用版の CRC32C（PA の pabb_CRC32_Basic.c）を確かめる
 *
 *  ホスト（x86）の通信層は SSE4.2 版を使うので、実機と同じ汎用版はここで別に試す。
 *  CRC32C の標準の検査値: "123456789" → 0xE3069283（初期値 0xFFFFFFFF、最後に反転）。
 *  PABotBase2 は最後の反転をしないので、期待値は ~0xE3069283 = 0x1CF96D7C。
 */
#include <stdio.h>
#include "Common/CRC32/pabb_CRC32_Basic.c"

int main(void){
    uint32_t crc = 0xFFFFFFFF;
    pabb_crc32c_buffer(&crc, "123456789", 9);
    if (crc != 0x1CF96D7Cu){
        printf("test_crc32_basic: FAIL got 0x%08lx\n", (unsigned long)crc);
        return 1;
    }
    /*  分けて計算しても同じになること（ストリームで少しずつ計算するため）  */
    uint32_t crc2 = 0xFFFFFFFF;
    pabb_crc32c_buffer(&crc2, "1234", 4);
    pabb_crc32c_buffer(&crc2, "56789", 5);
    if (crc2 != crc){
        printf("test_crc32_basic: FAIL split 0x%08lx\n", (unsigned long)crc2);
        return 1;
    }
    printf("test_crc32_basic: OK\n");
    return 0;
}
