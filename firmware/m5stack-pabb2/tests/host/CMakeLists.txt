# ホストでの試験用ビルド（ESP-IDF は不要）
#   cmake -S firmware/m5stack-pabb2/tests/host -B <build_dir> -G Ninja
#   cmake --build <build_dir>
cmake_minimum_required(VERSION 3.16)
project(m5stack_pabb2_host_tests CXX C)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

set(FW_ROOT ${CMAKE_CURRENT_LIST_DIR}/../..)
set(PA_ROOT ${FW_ROOT}/third_party/pa_arduino_source)

set(PA_SOURCES
    ${PA_ROOT}/Common/CRC32/pabb_CRC32.c
    ${PA_ROOT}/Common/ControllerStates/NintendoSwitch_OemController_State.cpp
    ${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketParser.cpp
    ${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketSender.cpp
    ${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2_StreamCoalescer.cpp
    ${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.cpp
)
set(CORE_SOURCES
    ${FW_ROOT}/src/core/command_queue.cpp
    ${FW_ROOT}/src/core/pabb2_device.cpp
    ${FW_ROOT}/src/core/keepalive.cpp
    ${FW_ROOT}/src/core/ns1_pro_protocol.cpp
    ${FW_ROOT}/src/core/u8g2_subset.cpp
    ${FW_ROOT}/src/core/ui_settings.cpp
)

add_library(pabb2_core STATIC ${PA_SOURCES} ${CORE_SOURCES})
target_include_directories(pabb2_core PUBLIC
    ${PA_ROOT}
    ${FW_ROOT}/src/platform/common
    ${FW_ROOT}/src/core
)
# PABB2_FIRMWARE: PA の通信層をデバイス側として組む（PabbTime.h などを読む）
# PABB2_SIZING_OVERRIDE: バッファの大きさを PABotBase2_Config.h で決める
target_compile_definitions(pabb2_core PUBLIC PABB2_FIRMWARE PABB2_SIZING_OVERRIDE)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(pabb2_core PRIVATE -Wall -Wextra -Wno-unused-parameter)
    # x86 では PA の CRC32 が SSE4.2 の命令を使う（ESP32 では汎用版。test_crc32_basic で試す）
    if(CMAKE_SYSTEM_PROCESSOR MATCHES "AMD64|x86_64|i.86")
        target_compile_options(pabb2_core PUBLIC -msse4.2)
    endif()
endif()

add_executable(test_crc32_basic test_crc32_basic.c)
target_include_directories(test_crc32_basic PRIVATE ${PA_ROOT})

add_executable(pabb2_host_device host_device_main.cpp)
target_link_libraries(pabb2_host_device PRIVATE pabb2_core)
if(WIN32)
    target_link_libraries(pabb2_host_device PRIVATE ws2_32)
    # Strawberry Perl の MinGW などで、実行時の DLL を探さずに済むようにする
    if(MINGW)
        target_link_options(pabb2_host_device PRIVATE -static)
    endif()
endif()

add_executable(test_command_queue test_command_queue.cpp)
target_link_libraries(test_command_queue PRIVATE pabb2_core)
if(MINGW)
    target_link_options(test_command_queue PRIVATE -static)
endif()

add_executable(test_keepalive test_keepalive.cpp)
target_link_libraries(test_keepalive PRIVATE pabb2_core)
if(MINGW)
    target_link_options(test_keepalive PRIVATE -static)
endif()

add_executable(test_ui_settings test_ui_settings.cpp)
target_link_libraries(test_ui_settings PRIVATE pabb2_core)
if(MINGW)
    target_link_options(test_ui_settings PRIVATE -static)
endif()

add_executable(test_u8g2_subset test_u8g2_subset.cpp)
target_link_libraries(test_u8g2_subset PRIVATE pabb2_core)
if(MINGW)
    target_link_options(test_u8g2_subset PRIVATE -static)
endif()
# LovyanGFX が手元にあれば（external/toolchains/LovyanGFX、リポジトリには入れない）、本物の IPA ゴシック 16 でも確かめる
set(LOVYANGFX_ROOT "${FW_ROOT}/../../external/toolchains/LovyanGFX" CACHE PATH "LovyanGFX のソース（無ければ作り物のフォントだけで試験）")
if(EXISTS "${LOVYANGFX_ROOT}/src/lgfx/Fonts/IPA/lgfx_font_japan.c")
    target_sources(test_u8g2_subset PRIVATE "${LOVYANGFX_ROOT}/src/lgfx/Fonts/IPA/lgfx_font_japan.c")
    target_compile_definitions(test_u8g2_subset PRIVATE HAVE_LGFX_FONT_JAPAN)
endif()
add_executable(test_buttons test_buttons.cpp)
target_link_libraries(test_buttons PRIVATE pabb2_core)
if(MINGW)
    target_link_options(test_buttons PRIVATE -static)
endif()
add_executable(test_ns1_pro_protocol test_ns1_pro_protocol.cpp)
target_link_libraries(test_ns1_pro_protocol PRIVATE pabb2_core)
if(MINGW)
    target_link_options(test_ns1_pro_protocol PRIVATE -static)
endif()
# BTstack が手元にあれば（external/toolchains/btstack、リポジトリには入れない）、その HID 記述子の解析で長さを確かめる
set(BTSTACK_ROOT ${FW_ROOT}/../../external/toolchains/btstack CACHE PATH "BTstack の場所（任意）")
if(EXISTS ${BTSTACK_ROOT}/src/btstack_hid_parser.c)
    target_sources(test_ns1_pro_protocol PRIVATE
        ${BTSTACK_ROOT}/src/btstack_hid_parser.c
        ${BTSTACK_ROOT}/src/btstack_util.c
    )
    target_include_directories(test_ns1_pro_protocol PRIVATE ${BTSTACK_ROOT}/src ${CMAKE_CURRENT_LIST_DIR}/btstack_host)
    target_compile_definitions(test_ns1_pro_protocol PRIVATE BTSTACK_HID_PARSER)
endif()
