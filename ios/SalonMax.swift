import SwiftUI
import WebKit

@main
struct SalonMaxApp: App {
    var body: some Scene { WindowGroup { PortalView() } }
}

struct PortalView: View {
    @AppStorage("salonCode") private var salonCode = ""
    @State private var selection = ""
    @State private var showingSalons = false
    @State private var loading = true
    @State private var failed = false
    @State private var canGoBack = false
    @State private var refresh = 0
    @State private var back = 0
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        NavigationStack {
            ZStack {
                PortalWebView(url: portalURL, refresh: refresh, back: back,
                              loading: $loading, failed: $failed, canGoBack: $canGoBack)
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
            .safeAreaInset(edge: .top, spacing: 0) {
                if loading { ProgressView("Connecting to your salon…").padding(8) }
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
                    Button("Choose salon") { selection = salonCode; showingSalons = true }
                }
            }
            .sheet(isPresented: $showingSalons) {
                NavigationStack {
                    Form {
                        Section("Your salon") {
                            TextField("Salon code", text: $selection)
                                .textInputAutocapitalization(.never).autocorrectionDisabled()
                            Text("Ask your salon for its Salon Max code. Each salon has its own account.")
                            Button("Open salon") {
                                salonCode = selection.trimmingCharacters(in: .whitespacesAndNewlines)
                                showingSalons = false
                            }.disabled(!validSelection)
                        }
                    }
                    .navigationTitle("Choose salon")
                    .toolbar { Button("Cancel") { showingSalons = false } }
                }
            }
        }
    }

    private var validSelection: Bool {
        selection.trimmingCharacters(in: .whitespacesAndNewlines)
            .range(of: #"^[a-zA-Z0-9_-]{1,100}$"#, options: .regularExpression) != nil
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
        init(_ parent: PortalWebView) { self.parent = parent }
        func webView(_ view: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            parent.loading = true; parent.failed = false
        }
        func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
            parent.loading = false; parent.failed = false; parent.canGoBack = view.canGoBack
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
            if target.host == "www.salonmax.co.uk", target.path.hasPrefix("/salon/") {
                decisionHandler(.allow)
            } else if (target.host == "checkout.stripe.com" || (target.host == "ico.org.uk" && action.navigationType == .linkActivated)), action.targetFrame?.isMainFrame != false {
                decisionHandler(.cancel)
                parent.loading = false
                UIApplication.shared.open(target)
            } else { decisionHandler(.cancel) }
        }
    }
}
