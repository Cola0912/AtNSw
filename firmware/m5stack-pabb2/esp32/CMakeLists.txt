# AutoNSW の M5Stack GRAY 用 PABotBase2 互換ファーム（ESP-IDF のプロジェクト）
#
#   . $IDF_PATH/export.ps1        # ESP-IDF v6.1
#   idf.py set-target esp32
#   idf.py build
#
# 書き込み（idf.py flash）は COM4 だけに、利用者の許可を得てから。手順は docs/設計方針.md の Phase 13。
cmake_minimum_required(VERSION 3.16)

# BTstack（v1.8.3）。既定は external/toolchains/btstack（リポジトリには入れない）。環境変数 BTSTACK_ROOT でも指定できる。
if(NOT DEFINED ENV{BTSTACK_ROOT})
    get_filename_component(BTSTACK_DEFAULT "${CMAKE_CURRENT_LIST_DIR}/../../../external/toolchains/btstack" ABSOLUTE)
    set(ENV{BTSTACK_ROOT} "${BTSTACK_DEFAULT}")
endif()
if(NOT EXISTS "$ENV{BTSTACK_ROOT}/src/btstack.h")
    message(FATAL_ERROR "BTstack が見つからない: $ENV{BTSTACK_ROOT}")
endif()

# LovyanGFX（LCD の描画。MIT / BSD-2-Clause）。既定は external/toolchains/LovyanGFX（リポジトリには入れない）。
if(NOT DEFINED LOVYANGFX_ROOT)
    get_filename_component(LOVYANGFX_ROOT "${CMAKE_CURRENT_LIST_DIR}/../../../external/toolchains/LovyanGFX" ABSOLUTE)
endif()
if(NOT EXISTS "${LOVYANGFX_ROOT}/src/LovyanGFX.hpp")
    message(FATAL_ERROR "LovyanGFX が見つからない: ${LOVYANGFX_ROOT}")
endif()
list(APPEND EXTRA_COMPONENT_DIRS "${LOVYANGFX_ROOT}")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
include($ENV{BTSTACK_ROOT}/port/esp32/components/btstack/cmake/BTstack_project.cmake)
project(autonsw_m5stack_pabb2)
