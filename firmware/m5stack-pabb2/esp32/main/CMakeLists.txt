# main の部品。src/core と PA の通信層（third_party）はホストの試験と同じファイルを使う。
set(FW_ROOT ${CMAKE_CURRENT_LIST_DIR}/../..)
set(PA_ROOT ${FW_ROOT}/third_party/pa_arduino_source)

idf_component_register(
    SRCS
        "main.cpp"
        "uart_stream.cpp"
        "bt_ns1_backend.cpp"
        "ui_task.cpp"
        "settings_store.cpp"
        "${PA_ROOT}/Common/CRC32/pabb_CRC32.c"
        "${PA_ROOT}/Common/ControllerStates/NintendoSwitch_OemController_State.cpp"
        "${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketParser.cpp"
        "${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketSender.cpp"
        "${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2_StreamCoalescer.cpp"
        "${PA_ROOT}/Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.cpp"
        "${FW_ROOT}/src/core/command_queue.cpp"
        "${FW_ROOT}/src/core/pabb2_device.cpp"
        "${FW_ROOT}/src/core/keepalive.cpp"
        "${FW_ROOT}/src/core/ns1_pro_protocol.cpp"
        "${FW_ROOT}/src/core/u8g2_subset.cpp"
        "${FW_ROOT}/src/core/ui_settings.cpp"
    INCLUDE_DIRS
        "."
        "${PA_ROOT}"
        "${FW_ROOT}/src/platform/common"
        "${FW_ROOT}/src/core"
    REQUIRES
        esp_driver_uart
        esp_timer
        btstack
        bt
        esp_phy
        nvs_flash
        esp_driver_gpio
        LovyanGFX
)

# PABB2_FIRMWARE: PA の通信層をデバイス側として組む（PabbTime.h などを読む）
# PABB2_SIZING_OVERRIDE: バッファの大きさを PABotBase2_Config.h で決める
target_compile_definitions(${COMPONENT_LIB} PUBLIC PABB2_FIRMWARE PABB2_SIZING_OVERRIDE)
target_compile_options(${COMPONENT_LIB} PRIVATE -Wno-unused-parameter)
