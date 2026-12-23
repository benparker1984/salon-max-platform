import XCTest

// Screenshot-only target. This code is never included in the distributed app.
final class DemoScreenshots: XCTestCase {
    func testDemoScreens() throws {
        continueAfterFailure = false
        guard let password = ProcessInfo.processInfo.environment["SALONMAX_DEMO_PASSWORD"],
              !password.isEmpty else {
            throw XCTSkip("Encrypted demo credential is required for signed-in captures")
        }
        let app = XCUIApplication()
        app.launchArguments = ["-salonCode", "biz_salon-max-apple-review-d"]
        app.launch()
        let email = app.webViews.textFields.firstMatch
        XCTAssertTrue(email.waitForExistence(timeout: 40))
        capture(app, "00-login-diagnostic")
        email.tap()
        email.typeText("apple-review@example.com")
        let secret = app.webViews.secureTextFields.firstMatch
        secret.tap()
        secret.typeText(password)
        app.webViews.buttons["Sign in"].tap()
        XCTAssertTrue(app.webViews.staticTexts["60 available"].waitForExistence(timeout: 40))
        XCTAssertTrue(app.webViews.staticTexts["Alex Reviewer"].exists)
        capture(app, "01-account-overview")

        app.webViews.staticTexts["My account card"].tap()
        let qr = app.webViews.images["Your personal salon account QR code"]
        XCTAssertTrue(qr.waitForExistence(timeout: 20))
        app.webViews.firstMatch.swipeUp()
        capture(app, "02-account-card")

        let topUp = app.webViews.links["Top up now"]
        for _ in 0..<4 {
            if topUp.isHittable { break }
            app.webViews.firstMatch.swipeDown()
        }
        topUp.tap()
        XCTAssertTrue(app.webViews.staticTexts["30 Minute Demo Course"].waitForExistence(timeout: 30))
        capture(app, "03-course-catalogue")

        let help = app.webViews.links["Help"]
        for _ in 0..<5 {
            if help.isHittable { break }
            app.webViews.firstMatch.swipeUp()
        }
        help.tap()
        XCTAssertTrue(app.webViews.staticTexts["Help with your account"].waitForExistence(timeout: 30))
        capture(app, "04-help")
    }

    private func capture(_ app: XCUIApplication, _ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
