import XCTest

// Screenshot-only target. Authentication still uses the ordinary server form.
final class DemoScreenshots: XCTestCase {
    func testDemoScreens() throws {
        continueAfterFailure = false
        guard let password = ProcessInfo.processInfo.environment["SALONMAX_DEMO_PASSWORD"], !password.isEmpty else {
            throw XCTSkip("Encrypted demo credential is required for signed-in captures")
        }
        let app = XCUIApplication()
        let screens = [("overview", "01-account-overview", "60 available"),
                       ("card", "02-account-card", "60 available"),
                       ("courses", "03-course-catalogue", "30 Minute Demo Course"),
                       ("help", "04-help", "Help with your account")]
        for (screen, name, expected) in screens {
            if app.state != .notRunning { app.terminate() }
            app.launchArguments = ["-salonCode", "biz_salon-max-apple-review-d"]
            app.launchEnvironment = ["SALONMAX_SCREENSHOT_PASSWORD": password,
                                     "SALONMAX_SCREENSHOT_SCREEN": screen]
            app.launch()
            let ready = app.webViews.staticTexts[expected].waitForExistence(timeout: 60)
            if !ready { capture(app, "diagnostic-" + screen) }
            XCTAssertTrue(ready)
            if screen == "overview" { XCTAssertTrue(app.webViews.staticTexts["Alex Reviewer"].exists) }
            if screen == "card" {
                XCTAssertTrue(app.webViews.images["Your personal salon account QR code"].waitForExistence(timeout: 20))
            }
            Thread.sleep(forTimeInterval: 1.5)
            capture(app, name)
        }
    }

    private func capture(_ app: XCUIApplication, _ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
