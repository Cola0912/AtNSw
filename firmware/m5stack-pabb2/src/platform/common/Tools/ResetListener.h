/*  ResetListener.h — AutoNSW 独自の実装（PA の公開ソースには含まれていない）
 *
 *  PA の FW 側通信層は、PC から ASK_RESET（セッションの張り直し）を受けると
 *  issue_reset_to_all() を呼ぶ。公式ファームウェアの実装は非公開なので、
 *  「登録された相手に順に知らせる」だけの最小の仕組みをここで用意する。
 *  メッセージ層（受信途中のメッセージを捨てる）とコマンドキュー（予約を捨てる）が登録する。
 */
#ifndef AutoNSW_ResetListener_H
#define AutoNSW_ResetListener_H

#include <stddef.h>

namespace PokemonAutomation{

class ResetListener{
public:
    virtual void on_session_reset() noexcept = 0;
protected:
    ~ResetListener() = default;
};

class ResetRunner{
public:
    static constexpr size_t MAX_LISTENERS = 8;

    bool add_reset_listener(ResetListener& listener) noexcept{
        if (m_count >= MAX_LISTENERS){
            return false;
        }
        m_listeners[m_count++] = &listener;
        return true;
    }

protected:
    void issue_reset_to_all() noexcept{
        for (size_t c = 0; c < m_count; c++){
            m_listeners[c]->on_session_reset();
        }
    }

private:
    ResetListener* m_listeners[MAX_LISTENERS] = {};
    size_t m_count = 0;
};

}
#endif
