import static org.junit.Assert.*;
import org.junit.Test;

public class CyreneVersionTest {
    @Test public void currentVersionUpgradesEveryLegacyApk() {
        assertEquals(9019000, CyreneVersion.androidCode("0.9.1.0"));
        assertTrue(CyreneVersion.androidCode("0.9.1.0") > CyreneVersion.androidCode("0.9.0.999"));
        assertEquals(9009002, CyreneVersion.androidCode("0.9.0.2"));
        assertEquals(9002020, CyreneVersion.androidCode("0.9.0-beta20"));
        assertTrue(CyreneVersion.androidCode("0.9.0-beta20") > CyreneVersion.androidCode("0.9.0-beta19"));
    }

    @Test public void releasesAndPrereleasesKeepTheirOrder() {
        String[] versions = {"0.9.0-dev1", "0.9.0-dev999", "0.9.0-alpha0",
            "0.9.0-alpha999", "0.9.0-beta0", "0.9.0-beta18", "0.9.0-beta19", "0.9.0-beta20",
            "0.9.0-beta999", "0.9.0-rc0", "0.9.0-rc999", "0.9.0", "0.9.0.1", "0.9.0.2", "0.9.0.999",
            "0.9.1-dev0", "0.9.1.0", "0.9.1.1", "0.9.1.2", "0.9.1.3", "0.9.1.4", "0.9.1.5", "0.9.1.6", "0.9.1.7", "0.9.2.0", "0.9.2.1", "0.9.2.2", "0.9.2.3", "0.9.2.4", "0.9.2.5", "0.9.2.6", "0.9.2.7", "0.9.2.8", "0.9.2.9", "0.9.2.10", "0.9.2.11", "0.9.2.12", "0.9.99", "0.10.0-dev0", "0.99.99", "1.0.0-dev0"};
        for (int i = 1; i < versions.length; i++) {
            assertTrue(versions[i], CyreneVersion.androidCode(versions[i - 1]) < CyreneVersion.androidCode(versions[i]));
        }
    }

    @Test public void explicitZeroRevisionAliasesTheBaseStableRelease() {
        assertEquals(CyreneVersion.androidCode("0.9.1"), CyreneVersion.androidCode("0.9.1.0"));
        assertEquals(CyreneVersion.androidCode("0.9.0"), CyreneVersion.androidCode("0.9.0.0"));
        assertThrows(IllegalArgumentException.class, () -> CyreneVersion.androidCode("0.9.1.0-beta1"));
    }

    @Test public void boundsAvoidCollisionsAndAndroidOverflow() {
        assertTrue(CyreneVersion.androidCode("20.99.99") <= 2100000000);
        for (String value : new String[]{"21.0.0", "0.100.0", "0.1.100", "0.9.0-beta1000",
            "0.9.0.1000", "0.9.0.1-beta1", "0.9.0-preview1", "0.9.0+build1", "0.9.0-beta", "00.9.0", "0.0.0-dev0"}) {
            assertThrows(value, IllegalArgumentException.class, () -> CyreneVersion.androidCode(value));
        }
    }
}
