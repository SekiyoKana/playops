package com.playops.link

import org.junit.Assert.*
import org.junit.Test

class SwipeProfileTest {
    @Test fun acceleratedGestureRetainsEndpointsDurationAndContinuity() {
        for (acceleration in listOf(-1f, 0f, .5f, 1f)) {
            val segments = SwipeProfile.segments(100f, 900f, 200f, 50f, 451L, acceleration)
            assertEquals(100f, segments.first().x1)
            assertEquals(900f, segments.first().y1)
            assertEquals(200f, segments.last().x2)
            assertEquals(50f, segments.last().y2)
            assertEquals(451L, segments.sumOf { it.durationMs })
            assertTrue(segments.all { it.durationMs > 0 })
            segments.zipWithNext().forEach { (first, second) ->
                assertEquals(first.x2, second.x1)
                assertEquals(first.y2, second.y1)
            }
            assertTrue(segments.all { it.x1 in 100f..200f && it.x2 in 100f..200f && it.y1 in 50f..900f && it.y2 in 50f..900f })
        }
    }

    @Test fun positiveAccelerationIncreasesReleaseVelocity() {
        val forward = SwipeProfile.segments(0f, 0f, 1000f, 0f, 480L, 1f)
        val first = forward.first().let { (it.x2-it.x1)/it.durationMs }
        val last = forward.last().let { (it.x2-it.x1)/it.durationMs }
        assertTrue(last > first * 10)
        val reverse = SwipeProfile.segments(0f, 0f, 1000f, 0f, 480L, -1f)
        assertTrue(reverse.first().let { (it.x2-it.x1)/it.durationMs } > reverse.last().let { (it.x2-it.x1)/it.durationMs } * 10)
    }

    @Test fun invalidInputIsRejected() {
        for (acceleration in listOf(Float.NaN, Float.POSITIVE_INFINITY, -1.1f, 1.1f)) {
            try {
                SwipeProfile.segments(0f, 0f, 100f, 100f, 450L, acceleration)
                fail("Invalid acceleration accepted")
            } catch (_: IllegalArgumentException) { }
        }
    }
}
