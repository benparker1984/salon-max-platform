import Combine
import UIKit
import UserNotifications
import WebKit

@MainActor
final class CourseNotifications: NSObject, ObservableObject {
    static let shared = CourseNotifications()
    @Published var destination: URL?
    private weak var webView: WKWebView?
    private var deviceToken: String?
    private var pendingEnable = false
    let installation: String = {
        if let saved = UserDefaults.standard.string(forKey: "coursePushInstallation") { return saved }
        let value = UUID().uuidString
        UserDefaults.standard.set(value, forKey: "coursePushInstallation")
        return value
    }()

    func prepare(_ view: WKWebView, load: @escaping () -> Void) {
        webView = view
        guard let cookie = HTTPCookie(properties: [
            .domain: "www.salonmax.co.uk", .path: "/salon/", .name: "salonmax_push_install",
            .value: installation, .secure: "TRUE", .expires: Date().addingTimeInterval(365 * 86400),
            HTTPCookiePropertyKey("HttpOnly"): "TRUE", HTTPCookiePropertyKey("SameSite"): "Lax"
        ]) else { return }
        view.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) {
            DispatchQueue.main.async { load() }
        }
    }

    func enable(in view: WKWebView) {
        webView = view
        Task {
            do {
                let allowed = try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
                guard allowed else {
                    await sync(view, enable: false, revoke: true)
                    message("Notifications are off in iPhone Settings. You can enable them there, then try again.", in: view)
                    return
                }
                pendingEnable = true
                if deviceToken == nil { UIApplication.shared.registerForRemoteNotifications() }
                else { await sync(view, enable: true) }
            } catch { message("Unable to request notification permission. Please try again.", in: view) }
        }
    }

    func registered(_ token: Data) {
        deviceToken = token.map { String(format: "%02x", $0) }.joined()
        if let view = webView { Task { await sync(view, enable: pendingEnable) } }
    }

    func registrationFailed(_ error: Error) {
        pendingEnable = false
        if let view = webView {
            let failure = error as NSError
            let detail = failure.code == 3000
                ? "This app build is missing Apple push permission. Please update to the latest TestFlight build."
                : "Apple notification registration failed (\(failure.domain) \(failure.code)). Please try again."
            message(detail, in: view)
        }
    }

    func didFinish(_ view: WKWebView) {
        webView = view
        Task {
            let settings = await UNUserNotificationCenter.current().notificationSettings()
            if settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional {
                if deviceToken == nil { UIApplication.shared.registerForRemoteNotifications() }
                else { await sync(view, enable: false) }
            } else { await sync(view, enable: false, revoke: true) }
        }
    }

    private func sync(_ view: WKWebView, enable: Bool, revoke: Bool = false) async {
        guard let url = view.url, url.host == "www.salonmax.co.uk", url.scheme == "https" else { return }
        let parts = url.path.split(separator: "/")
        guard parts.count >= 2, parts[0] == "salon" else { return }
        let tenant = String(parts[1])
        guard SalonScope.allows(url, tenant: tenant), revoke || deviceToken != nil else { return }
        #if DEBUG
        let environment = "sandbox"
        #else
        let environment = "production"
        #endif
        do {
            let result = try await view.callAsyncJavaScript("""
                const csrf=document.querySelector('input[name="csrf"]')?.value;
                if (!csrf) return {ok:false};
                const response=await fetch('/salon/'+encodeURIComponent(tenant)+'/customer/notifications/device',{
                  method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},
                  body:JSON.stringify({csrf,installation,token,environment,enable,revoke})});
                if(!response.ok) return {ok:false};
                return await response.json();
                """, arguments: ["tenant": tenant, "installation": installation, "token": deviceToken ?? "",
                                 "environment": environment, "enable": enable, "revoke": revoke],
                in: nil, contentWorld: .page) as? [String: Any]
            if enable {
                pendingEnable = false
                if result?["enabled"] as? Bool == true { view.reload() }
                else { message("Sign in to your linked customer account and try enabling notifications again.", in: view) }
            }
        } catch {
            if enable { message("Unable to save notification preferences. Check your connection and try again.", in: view) }
        }
    }

    private func message(_ text: String, in view: WKWebView) {
        Task { _ = try? await view.callAsyncJavaScript(
            "const status=document.getElementById('course-push-message');if(status)status.textContent=text;",
            arguments: ["text": text], in: nil, contentWorld: .page) }
    }

    func open(_ info: [AnyHashable: Any]) {
        guard let data = info["salonmax"] as? [String: String],
              let url = SalonScope.courseNotificationURL(data) else { return }
        destination = url
    }
}

final class CourseNotificationDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }
    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) {
        Task { @MainActor in CourseNotifications.shared.registered(token) }
    }
    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        Task { @MainActor in CourseNotifications.shared.registrationFailed(error) }
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completion: @escaping (UNNotificationPresentationOptions) -> Void) {
        completion([.banner, .list, .sound])
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completion: @escaping () -> Void) {
        Task { @MainActor in CourseNotifications.shared.open(response.notification.request.content.userInfo) }
        completion()
    }
}
