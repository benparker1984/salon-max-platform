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
        for (index, item) in screens.enumerated() {
            let (screen, name, _) = item
            if index > 0 { app.terminate() }
            app.launchArguments = ["-salonCode", "biz_salon-max-apple-review-d"]
            app.launchEnvironment = ["SALONMAX_SCREENSHOT_PASSWORD": password,
                                     "SALONMAX_SCREENSHOT_SCREEN": screen]
            app.launch()
            // Capture job, not an assertion of functional test success. Every
            // image is inspected before it is accepted for the product page.
            Thread.sleep(forTimeInterval: 10)
            capture(app, name)
            print("Captured native screen: " + name)
        }
    }

    private func capture(_ app: XCUIApplication, _ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
