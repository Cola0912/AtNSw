/*  btstack_config.h — AutoNSW の M5Stack ファームが使う BTstack の設定
 *
 *  使うのは Classic の HID 機器（NS1 の Pro コントローラーの模倣）だけ。ただし BTstack の ESP32 の部品は
 *  BLE・メッシュ・音声のソースもすべて組むので、それらが組めるだけの定義は BTstack v1.8.3 の port/esp32 の
 *  雛形の設定どおりに置く（呼ばない機能はリンクの段階で落ちる）。
 *  雛形との違い: ログ（ENABLE_LOG_*）と標準入力（HAVE_BTSTACK_STDIN）を外した。
 *  UART0 は PC との通信だけに使うため（sdkconfig.defaults でコンソールも止めている）。
 *  ENABLE_PRINTF_HEXDUMP は hci_dump_embedded_stdout.c を組むためだけに置く（HCI の記録は有効にしない）。
 */
#ifndef BTSTACK_CONFIG_H
#define BTSTACK_CONFIG_H

#include "sdkconfig.h"
#include "esp_idf_version.h"

// ---- ポートの機能 ----
#define HAVE_ASSERT
#define HAVE_EMBEDDED_TIME_MS
#define HAVE_FREERTOS_INCLUDE_PREFIX
#define HAVE_FREERTOS_TASK_NOTIFICATIONS
#define HAVE_HAL_UART_BUFFERS
#define HAVE_MALLOC
#define HAVE_BTSTACK_AUDIO_EFFECTIVE_SAMPLERATE

#define ENABLE_HCI_CONTROLLER_TO_HOST_FLOW_CONTROL
#define ENABLE_PRINTF_HEXDUMP

#define ENABLE_BLE
#define ENABLE_CLASSIC

// ---- Classic ----
#define ENABLE_HFP_WIDE_BAND_SPEECH
#define ENABLE_SCO_OVER_HCI
#define ENABLE_L2CAP_ENHANCED_RETRANSMISSION_MODE
#define ENABLE_CLASSIC_LEGACY_CONNECTIONS_FOR_SCO_DEMOS
#define ENABLE_CROSS_TRANSPORT_KEY_DERIVATION
// ペアリングの鍵（リンクキー）は TLV → NVS に保存する（btstack_init が設定する）
#define NVM_NUM_LINK_KEYS 16

// ---- BLE（組むためだけ。使わない） ----
#define ENABLE_ATT_DELAYED_RESPONSE
#define ENABLE_L2CAP_LE_CREDIT_BASED_FLOW_CONTROL_MODE
#define ENABLE_LE_CENTRAL
#define ENABLE_LE_DATA_LENGTH_EXTENSION
#define ENABLE_LE_EXTENDED_ADVERTISING
#define ENABLE_LE_ISOCHRONOUS_STREAMS
#define ENABLE_LE_PERIODIC_ADVERTISING
#define ENABLE_LE_PERIPHERAL
#define ENABLE_LE_SECURE_CONNECTIONS
#if (ESP_IDF_VERSION >= ESP_IDF_VERSION_VAL(5, 4, 2)) && defined(CONFIG_BT_SMP_CRYPTO_STACK_TINYCRYPT)
#define HAVE_ESP_IDF_TINYCRYPT_ECC_P256
#else
#define ENABLE_MICRO_ECC_FOR_LE_SECURE_CONNECTIONS
#endif
#define NVM_NUM_DEVICE_DB_ENTRIES 16
#define ENABLE_MESH
#define ENABLE_MESH_ADV_BEARER
#define ENABLE_MESH_GATT_BEARER
#define ENABLE_MESH_PB_ADV
#define ENABLE_MESH_PB_GATT
#define ENABLE_MESH_PROVISIONER
#define ENABLE_MESH_PROXY_SERVER
#define MAX_NR_MESH_SUBNETS            2
#define MAX_NR_MESH_TRANSPORT_KEYS    16
#define MAX_NR_MESH_VIRTUAL_ADDRESSES 16
#define MAX_NR_MESH_NETWORK_KEYS      (MAX_NR_MESH_SUBNETS+1)

// ---- 大きさ ----
#define HCI_ACL_PAYLOAD_SIZE (1691 + 4)
#define HCI_HOST_ACL_PACKET_LEN 1024
#define HCI_HOST_ACL_PACKET_NUM 20
#define HCI_HOST_SCO_PACKET_LEN 60
#define HCI_HOST_SCO_PACKET_NUM 10

#endif
