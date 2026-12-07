# AutoNSW の M5Stack GRAY 用 PABotBase2 互換ファーム（ESP-IDF のプロジェクト）
#
#   . $IDF_PATH/export.ps1        # ESP-IDF v6.1
#   idf.py set-target esp32
#   idf.py build
#
# 書き込み（idf.py flash）は COM4 だけに、利用者の許可を得てから。手順は docs/設計方針.md の Phase 13。
cmake_minimum_required(VERSION 3.16)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(autonsw_m5stack_pabb2)
