package com.playops.link

/** Normalized constant acceleration, with unchanged endpoints and total duration. */
internal object SwipeProfile {
    data class Segment(val x1: Float, val y1: Float, val x2: Float, val y2: Float, val durationMs: Long)

    fun segments(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long, acceleration: Float): List<Segment> {
        require(acceleration.isFinite() && acceleration in -1f..1f) { "滑动加速度无效" }
        require(durationMs in 50L..5000L) { "滑动时长无效" }
        require(listOf(x1, y1, x2, y2).all { it.isFinite() && it >= 0f }) { "滑动坐标无效" }
        val count = (durationMs / 30).toInt().coerceIn(2, 16)
        fun position(index: Int): Pair<Float, Float> {
            val t = index.toDouble() / count
            val progress = t + acceleration * t * (t - 1)
            return Pair((x1 + (x2-x1)*progress).toFloat(), (y1 + (y2-y1)*progress).toFloat())
        }
        return (0 until count).map { index ->
            val start = position(index)
            val end = position(index+1)
            Segment(start.first, start.second, end.first, end.second,
                    durationMs*(index+1)/count - durationMs*index/count)
        }
    }
}
