package sample;

import java.util.Map;
import org.testng.Assert;
import org.testng.IRetryAnalyzer;
import org.testng.ITestResult;
import org.testng.SkipException;
import org.testng.annotations.BeforeMethod;
import org.testng.annotations.DataProvider;
import org.testng.annotations.Test;

/** One test for each kind of result Sentinel has to read. */
public class ShopTests {

    public static class Once implements IRetryAnalyzer {
        private int tries = 0;

        @Override
        public boolean retry(ITestResult result) {
            return tries++ < 1;
        }
    }

    private static int flaky = 0;

    @BeforeMethod
    public void open() {
    }

    @TestCaseInfo(id = "TC_001")
    @Test(groups = "smoke", description = "The site address is the one Sentinel named")
    public void siteIsSet() {
        Assert.assertEquals(System.getProperty("base.url"), "https://staging.shop.test");
    }

    @TestCaseInfo(id = "TC_002")
    @Test(groups = "smoke", description = "The manager can sign in")
    public void managerSignsIn() {
        if (Role.MANAGER.password() == null) {
            throw new SkipException("No credentials for Shop Manager");
        }
    }

    @TestCaseInfo(id = "TC_003")
    @Test(description = "The cart total is right", retryAnalyzer = Once.class)
    public void cartTotal() {
        Assert.assertEquals(90, 100, "Cart total");
    }

    @TestCaseInfo(id = "TC_004")
    @Test(description = "The orders page opens")
    public void ordersOpen() {
        throw new IllegalStateException("Unable to locate element: orders.save");
    }

    @TestCaseInfo(id = "TC_005")
    @Test(description = "Search answers in time", retryAnalyzer = Once.class)
    public void searchAnswers() {
        Assert.assertTrue(flaky++ > 0, "No answer yet");
    }

    @DataProvider
    public Object[][] logins() {
        return new Object[][] {
            {Map.of("TC_ID", "TC_006", "Password", String.valueOf(Role.MANAGER.password()))}
        };
    }

    @Test(dataProvider = "logins", description = "Sign-in rows from the data file")
    public void signInRows(Map<String, String> row) {
        Assert.assertNotNull(row.get("Password"));
    }
}
