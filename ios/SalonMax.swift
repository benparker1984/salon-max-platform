import SwiftUI
import WebKit

@main
struct SalonMaxApp: App {
    @UIApplicationDelegateAdaptor(CourseNotificationDelegate.self) var notificationDelegate
    var body: some Scene { WindowGroup { PortalView() } }
}

struct PortalView: View {
    @AppStorage("salonCode") private var salonCode = ""
    @State private var setupError = ""
    @State private var creatingAccount = false
    @State private var bindingSalon = false
    @State private var showScanner = false
    @State private var pendingLinkURL: URL?
    @ObservedObject private var courseNotifications = CourseNotifications.shared
    @State private var notificationDestination: URL?
    @State private var qrNavigation = 0
    @State private var linkMessage = false
    @State private var loading = true
    @State private var failed = false
    @State private var canGoBack = false
    @State private var refresh = 0
    @State private var back = 0
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        NavigationStack {
            ZStack {
                if salonCode.isEmpty && !creatingAccount {
                    Form {
                        Section("Welcome to Salon Max") {
                            Text("Create an account, then scan a QR to connect to your salon or link your existing minutes.")
                            Button { creatingAccount = true } label: {
                                Label("Create account", systemImage: "person.badge.plus")
                            }
                            Button { showScanner = true } label: {
                                Label("Link my existing account", systemImage: "person.crop.circle.badge.checkmark")
                            }.disabled(bindingSalon)
                            Text("Already have minutes at your salon? Ask staff to show your personal linking QR, then scan it here. The QR finds your salon automatically.")
                            Button { showScanner = true } label: {
                                Label("New customer · scan salon QR", systemImage: "qrcode.viewfinder")
                            }.disabled(bindingSalon)
                            Text("Scan the salon QR displayed at reception to create an account or sign in.")
                            if bindingSalon { ProgressView("Opening your salon…") }
                            if !setupError.isEmpty { Text(setupError).foregroundStyle(.red) }
                        }
                    }
                } else {
                PortalWebView(url: portalURL, refresh: refresh, back: back, qrNavigation: qrNavigation,
                              loading: $loading, failed: $failed, canGoBack: $canGoBack,
                              scanQR: { showScanner = true })
                    .id(salonCode)
                if failed {
                    VStack(spacing: 16) {
                        Image(systemName: "wifi.exclamationmark").font(.largeTitle)
                        Text("Unable to connect").font(.headline)
                        Text("Check your connection and try again. If a purchase was interrupted, check your account before ordering again.")
                            .multilineTextAlignment(.center)
                        Button("Try again") { refresh += 1 }
                    }.padding().frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(Color(.systemBackground))
                }
                }
            }
            .onReceive(courseNotifications.$destination) { destination in
                guard let target = destination, !salonCode.isEmpty,
                      target.path == "/salon/\(salonCode)/customer/history",
                      SalonScope.allows(target, tenant: salonCode) else { return }
                notificationDestination = target
                qrNavigation += 1
            }
            .safeAreaInset(edge: .top, spacing: 0) {
                if !salonCode.isEmpty && loading { ProgressView("Connecting to your salon…").padding(8) }
            }
            .navigationTitle("Salon Max")
            .overlay {
                if scenePhase != .active {
                    Color(.systemBackground).ignoresSafeArea()
                        .overlay(Text("Salon Max").font(.headline))
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button { back += 1 } label: { Label("Back", systemImage: "chevron.left") }
                        .disabled(!canGoBack || loading)
                }
                ToolbarItemGroup(placement: .navigationBarTrailing) {
                    if !salonCode.isEmpty || creatingAccount {
                        Button { showScanner = true } label: { Label("Scan salon or linking QR", systemImage: "qrcode.viewfinder") }
                            .disabled(bindingSalon)
                    }
                    Button { refresh += 1 } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                        .disabled(loading)
                }
            }
            .onOpenURL { url in
                openSalonQR(url)
            }
            .sheet(isPresented: $showScanner) {
                SalonQRScanner(tenant: salonCode.isEmpty ? nil : salonCode) { url in openSalonQR(url) }
            }
            .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
                if let url = activity.webpageURL { openSalonQR(url) }
            }
            .alert("Your salon", isPresented: $linkMessage) {
                Button("OK", role: .cancel) {}
            } message: {
                Text("This app is already linked to your salon. A code for another business cannot change your account or minutes.")
            }
        }
    }

    private func openSalonQR(_ url: URL) {
        guard let code = SalonScope.entryCode(url) ?? SalonScope.linkCode(url) else { return }
        if !salonCode.isEmpty && salonCode != code { linkMessage = true; return }
        Task { @MainActor in
            if salonCode.isEmpty { await bindSalon(code) }
            guard salonCode == code else { return }
            pendingLinkURL = SalonScope.linkCode(url) != nil ? url : nil
            // A scan is a navigation command even when this same URL was opened before.
            qrNavigation += 1
        }
    }
    @MainActor private func bindSalon(_ code: String) async {
        guard SalonScope.validCode(code), !bindingSalon else { return }
        if !salonCode.isEmpty {
            if salonCode != code { linkMessage = true } else { refresh += 1 }
            return
        }
        bindingSalon = true
        defer { bindingSalon = false }
        do {
            let url = URL(string: "https://www.salonmax.co.uk/salon/\(code)/manifest.webmanifest")!
            let (data, response) = try await URLSession.shared.data(for: URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15))
            let manifest = try JSONSerialization.jsonObject(with: data) as? [String: Any]
            guard (response as? HTTPURLResponse)?.statusCode == 200,
                  response.url == url, manifest?["id"] as? String == "/salon/\(code)/" else {
                setupError = "Salon unavailable. Ask staff to check this QR code."; return
            }
            salonCode = code; setupError = ""
        } catch { setupError = "Unable to check your salon. Check your connection and try again." }
    }
    private var portalURL: URL {
        if let target = notificationDestination, target.path == "/salon/\(salonCode)/customer/history" { return target }
        if let link = pendingLinkURL, SalonScope.linkCode(link) == salonCode { return link }
        let root = URL(string: "https://www.salonmax.co.uk/salon/")!
        return salonCode.isEmpty ? root.appendingPathComponent("create-account") : root.appendingPathComponent(salonCode).appendingPathComponent("customer")
    }
}

struct PortalWebView: UIViewRepresentable {
    let url: URL
    let refresh: Int
    let back: Int
    let qrNavigation: Int
    @Binding var loading: Bool
    @Binding var failed: Bool
    @Binding var canGoBack: Bool
    let scanQR: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.add(context.coordinator, name: "courseNotifications")
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        view.allowsBackForwardNavigationGestures = true
        context.coordinator.navigation = PortalNavigation(target: url, scan: qrNavigation)
        CourseNotifications.shared.prepare(view) { view.load(URLRequest(url: url)) }
        return view
    }
    func updateUIView(_ view: WKWebView, context: Context) {
        let coordinator = context.coordinator
        coordinator.parent = self
        if let destination = coordinator.navigation.load(url, scan: qrNavigation) {
            view.load(URLRequest(url: destination))
        } else if coordinator.refresh != refresh {
            coordinator.refresh = refresh
            if view.url == nil { view.load(URLRequest(url: url)) } else { view.reload() }
        } else if coordinator.back != back {
            coordinator.back = back
            if view.canGoBack { view.goBack() }
        }
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        var parent: PortalWebView
        var navigation = PortalNavigation()
        var refresh = 0
        var back = 0
        init(_ parent: PortalWebView) { self.parent = parent }
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "courseNotifications", message.frameInfo.isMainFrame,
                  message.frameInfo.securityOrigin.protocol == "https",
                  message.frameInfo.securityOrigin.host == "www.salonmax.co.uk",
                  let body = message.body as? [String: String], body["action"] == "enable",
                  let view = message.webView, let url = view.url,
                  url.path.hasSuffix("/customer/notifications") else { return }
            CourseNotifications.shared.enable(in: view)
        }

        func webView(_ view: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            parent.loading = true; parent.failed = false
        }
        func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
            parent.loading = false; parent.failed = false; parent.canGoBack = view.canGoBack
            CourseNotifications.shared.didFinish(view)
            if let path = view.url?.path,
               path.contains("/customer/deletion-status/") || path.hasSuffix("/customer/information/account-deleted") {
                view.configuration.websiteDataStore.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(),
                    modifiedSince: .distantPast) {}
            }
        }
        func webView(_ view: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failure(error) }
        func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { failure(error) }
        private func failure(_ error: Error) {
            if (error as NSError).code == NSURLErrorCancelled { return }
            parent.loading = false; parent.failed = true
        }
        func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if let target = action.request.url, target.scheme == "mailto", action.navigationType == .linkActivated {
                decisionHandler(.cancel)
                UIApplication.shared.open(target)
                return
            }
            guard let target = action.request.url, target.scheme == "https", target.user == nil,
                  target.password == nil, target.port == nil || target.port == 443 else {
                decisionHandler(.cancel); return
            }
            let tenant = parent.url.path == "/salon/create-account" ? "" : (parent.url.path.split(separator: "/").dropFirst().first.map(String.init) ?? "")
            if SalonScope.scannerAction(target, tenant: tenant), action.navigationType == .linkActivated,
               action.targetFrame?.isMainFrame == true {
                decisionHandler(.cancel)
                parent.scanQR()
                return
            }
            if (tenant.isEmpty && SalonScope.registrationPage(target)) || SalonScope.allows(target, tenant: tenant) {
                decisionHandler(.allow)
            } else if (target.host == "checkout.stripe.com" || (target.host == "ico.org.uk" && action.navigationType == .linkActivated)), action.targetFrame?.isMainFrame != false {
                decisionHandler(.cancel)
                parent.loading = false
                UIApplication.shared.open(target)
            } else { decisionHandler(.cancel) }
        }
    }
}
