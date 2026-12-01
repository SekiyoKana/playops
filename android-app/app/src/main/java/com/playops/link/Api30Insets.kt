package com.playops.link

import android.view.View
import android.view.WindowInsets

/** Kept out of MainActivity so Android 8–10 never resolve WindowInsets.Type. */
object Api30Insets {
    fun apply(root: View, left: Int, top: Int, right: Int, bottom: Int) {
        root.setOnApplyWindowInsetsListener { view, insets ->
            val bars = insets.getInsets(WindowInsets.Type.systemBars())
            view.setPadding(left, top + bars.top, right, bottom + bars.bottom)
            insets
        }
    }
}
