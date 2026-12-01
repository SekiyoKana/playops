package com.playops.link

import org.junit.Assert.*
import org.junit.Test

class TextInputSpecTest {
    @Test fun acceptsExplicitSyntheticIdentityFields() {
        assertTrue(TextInputSpec.valid("测试用户", "real_name"))
        assertTrue(TextInputSpec.valid("00000000000000000X", "identity_number"))
        assertFalse(TextInputSpec.valid("测试用户"))
        assertFalse(TextInputSpec.valid("00000000000000000X"))
    }

    @Test fun preservesNumericPhoneAndSmsValidation() {
        assertTrue(TextInputSpec.valid("00000000000"))
        assertTrue(TextInputSpec.valid("0123"))
        assertTrue(TextInputSpec.valid("012345"))
        assertFalse(TextInputSpec.valid("secret"))
    }

    @Test fun rejectsMalformedOrUnsupportedInput() {
        assertFalse(TextInputSpec.valid("测试\n用户", "real_name"))
        assertFalse(TextInputSpec.valid("张", "real_name"))
        assertFalse(TextInputSpec.valid("0".repeat(17), "identity_number"))
        assertFalse(TextInputSpec.valid("0".repeat(17)+"x", "identity_number"))
        assertFalse(TextInputSpec.valid("secret", "password"))
    }
}
