/*  LocalMutex.h — AutoNSW 独自の実装（PA の公開ソースには含まれていない）
 *
 *  PA の FW 側通信層が使う Mutex / LockGuard。ESP-IDF は std::mutex（pthread 経由で
 *  FreeRTOS のミューテックス）を使えるので、ホストと実機で共通にする。
 *  ISR から呼ぶ用途はない（通信層はタスクの中だけで動かす）。
 */
#ifndef AutoNSW_LocalMutex_H
#define AutoNSW_LocalMutex_H

#include <mutex>

namespace PokemonAutomation{

class Mutex{
public:
    void lock() noexcept{ m_mutex.lock(); }
    void unlock() noexcept{ m_mutex.unlock(); }
    bool try_lock() noexcept{ return m_mutex.try_lock(); }
private:
    std::mutex m_mutex;
};

template <typename LockType>
class LockGuard{
public:
    explicit LockGuard(LockType& lock) : m_lock(lock){ m_lock.lock(); }
    ~LockGuard(){ m_lock.unlock(); }
    LockGuard(const LockGuard&) = delete;
    void operator=(const LockGuard&) = delete;
private:
    LockType& m_lock;
};

}
#endif
