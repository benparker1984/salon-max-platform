import SwiftUI
import WebKit

@main
struct SalonMaxApp: App {
    var body: some Scene { WindowGroup { PortalView() } }
}

struct PortalView: View {
    @AppStorage("salonCode") private var salonCode = ""
    @State private var selection = ""
    @State private var setupError = ""
    @State private var bindingSalon = false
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
                if salonCode.isEmpty {
                    Form {
                        Section("Your salon") {
                            Text("Scan your salon's QR code with the iPhone camera, or enter the code your salon gave you. Only your salon will appear here.")
                            TextField("Salon code", text: $selection)
                                .textInputAutocapitalization(.never).autocorrectionDisabled()
                            Button(bindingSalon ? "Checking salon…" : "Open my salon") {
                                Task { await bindSalon(selection.trimmingCharacters(in: .whitespacesAndNewlines)) }
                            }.disabled(!validSelection || bindingSalon)
                            if !setupError.isEmpty { Text(setupError).foregroundStyle(.red) }
                        }
                    }
                } else {
                PortalWebView(url: portalURL, refresh: refresh, back: back,
                              loading: $loading, failed: $failed, canGoBack: $canGoBack)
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
                    Button { refresh += 1 } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                        .disabled(loading)
                }
            }
            .onOpenURL { url in
                guard let code = SalonScope.entryCode(url) else { return }
                Task { await bindSalon(code) }
            }
            .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
                guard let url = activity.webpageURL, let code = SalonScope.entryCode(url) else { return }
                Task { await bindSalon(code) }
            }
            .alert("Your salon", isPresented: $linkMessage) {
                Button("OK", role: .cancel) {}
            } message: {
                Text("This app is already linked to your salon. A code for another business cannot change your account or minutes.")
            }
        }
    }

    private var validSelection: Bool {
        SalonScope.validCode(selection.trimmingCharacters(in: .whitespacesAndNewlines))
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
                setupError = "Salon not found. Check the code with your salon."; return
            }
            salonCode = code; setupError = ""
        } catch { setupError = "Unable to check your salon. Check your connection and try again." }
    }
    private var portalURL: URL {
        let root = URL(string: "https://www.salonmax.co.uk/salon/")!
        return salonCode.isEmpty ? root : root.appendingPathComponent(salonCode).appendingPathComponent("customer")
    }
}

struct PortalWebView: UIViewRepresentable {
    let url: URL
    let refresh: Int
    let back: Int
    @Binding var loading: Bool
    @Binding var failed: Bool
    @Binding var canGoBack: Bool

    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIView(context: Context) -> WKWebView {
        let view = WKWebView()
        view.navigationDelegate = context.coordinator
        view.allowsBackForwardNavigationGestures = true
        context.coordinator.loadedURL = url
        view.load(URLRequest(url: url))
        return view
    }
    func updateUIView(_ view: WKWebView, context: Context) {
        let coordinator = context.coordinator
        coordinator.parent = self
        if coordinator.loadedURL != url {
            coordinator.loadedURL = url
            view.load(URLRequest(url: url))
        } else if coordinator.refresh != refresh {
            coordinator.refresh = refresh
            if view.url == nil { view.load(URLRequest(url: url)) } else { view.reload() }
        } else if coordinator.back != back {
            coordinator.back = back
            if view.canGoBack { view.goBack() }
        }
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        var parent: PortalWebView
        var loadedURL: URL?
        var refresh = 0
        var back = 0
#if SCREENSHOT_CAPTURE
        private var screenshotLoginSubmitted = false
#endif
        init(_ parent: PortalWebView) { self.parent = parent }
        func webView(_ view: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            parent.loading = true; parent.failed = false
        }
        func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
            parent.loading = false; parent.failed = false; parent.canGoBack = view.canGoBack
#if SCREENSHOT_CAPTURE
            prepareSyntheticScreenshot(view)
#endif
            if let path = view.url?.path,
               path.contains("/customer/deletion-status/") || path.hasSuffix("/customer/information/account-deleted") {
                view.configuration.websiteDataStore.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(),
                    modifiedSince: .distantPast) {}
            }
        }
#if SCREENSHOT_CAPTURE
        // Only compiled by project.screenshots.yml, never by the release project.
        // Uses the ordinary CSRF-protected login form for one fixed synthetic salon.
        private func prepareSyntheticScreenshot(_ view: WKWebView) {
            let environment = ProcessInfo.processInfo.environment
            let base = "/salon/biz_salon-max-apple-review-d/"
            let currentPath = view.url?.path ?? ""
            guard view.url?.host == "www.salonmax.co.uk",
                  (currentPath == String(base.dropLast()) || currentPath.hasPrefix(base)),
                  let password = environment["SALONMAX_SCREENSHOT_PASSWORD"], !password.isEmpty,
                  let screen = environment["SALONMAX_SCREENSHOT_SCREEN"],
                  ["overview", "card", "courses", "help"].contains(screen),
                  let data = try? JSONSerialization.data(withJSONObject: ["login": "apple-review@example.com", "password": password]),
                  let credentials = String(data: data, encoding: .utf8) else { return }
            let script = """
            (() => {
              const login = document.querySelector('input[name="login"]');
              const password = document.querySelector('input[name="password"]');
              if (!login || !password) return 'ready';
              if (\(screenshotLoginSubmitted ? "true" : "false")) return 'login-failed';
              const credentials = \(credentials);
              login.value = credentials.login;
              password.value = credentials.password;
              login.form.requestSubmit();
              return 'submitted';
            })()
            """
            view.evaluateJavaScript(script) { [weak self, weak view] result, error in
                guard error == nil, let self = self, let view = view else { return }
                if result as? String == "submitted" { self.screenshotLoginSubmitted = true; return }
                guard result as? String == "ready" else { return }
                let suffix = screen == "courses" ? "customer/top-up" : screen == "help" ? "customer/information/support" : ""
                let path = base + suffix
                let slashes = CharacterSet(charactersIn: "/")
                if (view.url?.path ?? "").trimmingCharacters(in: slashes) != path.trimmingCharacters(in: slashes) {
                    view.load(URLRequest(url: URL(string: "https://www.salonmax.co.uk" + path)!))
                    return
                }
                if screen == "card" {
                    view.evaluateJavaScript("""
                    (() => {
                      const card = document.querySelector('#my-account-card > details');
                      if (card) { card.open = true; document.querySelector('.account-card-qr').scrollIntoView({block:'center'}); }
                    })()
                    """) { _, _ in self.publishScreenshotReady(view, screen: screen) }
                } else {
                    self.publishScreenshotReady(view, screen: screen)
                }
            }
        }
        private func publishScreenshotReady(_ view: WKWebView, screen: String, attempt: Int = 0) {
            guard attempt < 40 else { return }
            let expected = screen == "courses" ? "30 Minute Demo Course" : screen == "help" ? "Help with your account" : "60 available"
            guard let data = try? JSONSerialization.data(withJSONObject: [expected]),
                  let text = String(data: data, encoding: .utf8) else { return }
            let script = """
            (() => {
              const ready = document.body.innerText.includes(\(text)[0]);
              const qr = document.querySelector('.account-card-qr');
              return ready && (\(screen == "card" ? "true" : "false") ? !!qr && qr.complete && qr.naturalWidth > 0 : true);
            })()
            """
            view.evaluateJavaScript(script) { [weak self, weak view] result, error in
                guard let self = self, let view = view else { return }
                if error == nil, result as? Bool == true,
                   let folder = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first,
                   let data = try? JSONSerialization.data(withJSONObject: ["screen":screen,"state":"ready"]) {
                    try? data.write(to: folder.appendingPathComponent("screenshot-ready.json"), options: .atomic)
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                        self.publishScreenshotReady(view, screen: screen, attempt: attempt + 1)
                    }
                }
            }
        }
#endif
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
            let tenant = parent.url.path.split(separator: "/").dropFirst().first.map(String.init) ?? ""
            if SalonScope.allows(target, tenant: tenant) {
                decisionHandler(.allow)
            } else if (target.host == "checkout.stripe.com" || (target.host == "ico.org.uk" && action.navigationType == .linkActivated)), action.targetFrame?.isMainFrame != false {
                decisionHandler(.cancel)
                parent.loading = false
                UIApplication.shared.open(target)
            } else { decisionHandler(.cancel) }
        }
    }
}
