package com.playops.link

/**
 * Small process-local state shared between [LinkService] and [MainActivity].
 * Persisted values (host, port, token, device id) live in SharedPreferences instead.
 */
object LinkState {
    @Volatile
    var running: Boolean = false

    @Volatile
    var connected: Boolean = false

    @Volatile
    var paired: Boolean = false

    @Volatile
    var tokenInvalid: Boolean = false

    @Volatile
    var statusText: String = "未连接"

    @Volatile
    var lastError: String? = null
}
