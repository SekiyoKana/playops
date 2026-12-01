package com.playops.link

/** Only explicit workbench answer references may select an identity input kind. */
internal object TextInputSpec {
    fun valid(text: String, kind: String = ""): Boolean = when (kind) {
        "" -> Regex("(?:\\+?[0-9]{5,15}|[0-9]{4})").matches(text)
        "real_name" -> text.length in 2..60 && Regex("[\\p{L}]+(?:[ ·・.'-][\\p{L}]+)*").matches(text)
        "identity_number" -> Regex("[0-9]{17}[0-9X]").matches(text)
        else -> false
    }
}

enum class TextInputResult { APPLIED, NOT_APPLIED, UNCERTAIN }
