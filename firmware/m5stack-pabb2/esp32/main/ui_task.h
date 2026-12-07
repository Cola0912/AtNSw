/*  ui_task.h — LCD の表示とボタンの操作（Phase 3・4・10）
 *
 *  UiBridge の写しを読んで 5Hz で描く。変わった行だけを描き直す（1 行分の小さなスプライトに描いてから送る）。
 *  ページ: 状態・Switch との接続・スリープ防止・本体・設定
 *  ボタン（出来事は通信タスクが判定して UiBridge で渡す）:
 *    A 短押し  次のページ          B 短押し  前のページ（設定のページでは設定の変更に入る）
 *    C 押す    緊急停止（通信タスクがその場で止める。消灯中でも効く）
 *    C 長押し  緊急停止中なら解除の確認を出す（A: 解除する、B・C: やめる）
 *  設定の変更: A 短押しで次の項目、B 短押しで値を変える、A 長押し・「終わる」の行で B・60 秒の無操作で終わって保存する。
 *    スリープ防止の ALWAYS は確認の画面で A を押したときだけ。モードは保存しない（起動時は OFF）。
 *  表示の省電力（src/core/display_power.h）: 操作がなければ暗くし、さらに消す。消灯中のボタンは点けるだけ。
 */
#ifndef AutoNSW_Esp32_UiTask_H
#define AutoNSW_Esp32_UiTask_H

#include "ui_bridge.h"

namespace AutoNSW{

//  UI のタスクを起こす（コア 1、低い優先度）。
void start_ui_task(UiBridge& bridge);

}
#endif
