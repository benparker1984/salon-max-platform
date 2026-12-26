import Foundation

enum SalonScope {
    static func courseNotificationURL(_ data: [String: String]) -> URL? {
        guard let tenant = data["tenant"], validCode(tenant),
              let path = data["path"], path == "/salon/\(tenant)/customer/history",
              let url = URL(string: "https://www.salonmax.co.uk" + path),
              allows(url, tenant: tenant) else { return nil }
        return url
    }

    static func scannedURL(_ value: String, tenant: String?) -> URL? {
        guard value.count <= 2048, let url = URL(string: value),
              let code = entryCode(url) ?? linkCode(url), tenant == nil || tenant == code else { return nil }
        return url
    }

    static func linkCode(_ url: URL) -> String? {
        guard trusted(url), url.query == nil, url.fragment == nil,
              !url.absoluteString.contains("%") else { return nil }
        let parts = url.path.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 6, parts[0].isEmpty, parts[1] == "salon", validCode(String(parts[2])),
              parts[3] == "customer", parts[4] == "link-account",
              String(parts[5]).range(of: #"^[A-Za-z0-9_-]{43}$"#, options: .regularExpression) != nil else { return nil }
        return String(parts[2])
    }
    static func scannerAction(_ url: URL, tenant: String) -> Bool {
        trusted(url) && (tenant.isEmpty || validCode(tenant)) && url.query == nil && url.fragment == nil &&
            url.absoluteString == (tenant.isEmpty ? "https://www.salonmax.co.uk/salon/scan-qr" : "https://www.salonmax.co.uk/salon/" + tenant + "/customer/scan-qr")
    }

    static func registrationPage(_ url: URL) -> Bool {
        trusted(url) && url.query == nil && url.fragment == nil && url.path == "/salon/create-account"
    }

    static func scannedCode(_ value: String) -> String? {
        guard value.count <= 2048, let url = URL(string: value) else { return nil }
        return entryCode(url)
    }
    static func validCode(_ code: String) -> Bool {
        code.range(of: #"^[a-zA-Z0-9_-]{1,100}$"#, options: .regularExpression) == code.startIndex..<code.endIndex
    }

    static func trusted(_ url: URL) -> Bool {
        url.scheme == "https" && url.host == "www.salonmax.co.uk" &&
            url.user == nil && url.password == nil && (url.port == nil || url.port == 443)
    }

    static func entryCode(_ url: URL) -> String? {
        guard trusted(url), url.query == nil, url.fragment == nil else { return nil }
        let parts = url.path.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 4, parts[0].isEmpty, parts[1] == "salon",
              parts[3] == "customer-entry", validCode(String(parts[2])) else { return nil }
        return String(parts[2])
    }

    static func allows(_ url: URL, tenant: String) -> Bool {
        guard trusted(url), validCode(tenant) else { return false }
        if ["/salon/privacy", "/salon/support"].contains(url.path) { return true }
        // Foundation's URL.path drops the trailing slash on the dashboard URL.
        if url.path == "/salon/" + tenant { return true }
        let prefix = "/salon/" + tenant + "/"
        guard url.path.hasPrefix(prefix) else { return false }
        // Decode first, then reject traversal and encoded path separators.
        guard !url.path.split(separator: "/", omittingEmptySubsequences: false)
            .contains(where: { $0 == "." || $0 == ".." }),
            !url.absoluteString.lowercased().contains("%2f"),
            !url.absoluteString.lowercased().contains("%5c") else { return false }
        let page = String(url.path.dropFirst(prefix.count))
        return ["", "customer", "customer-entry", "buy", "logout", "preferences", "manifest.webmanifest"].contains(page) ||
            page.hasPrefix("customer/") || page.hasPrefix("activate/")
    }
}


/// Tracks navigation commands independently of redirects inside the web view.
struct PortalNavigation {
    var target: URL? = nil
    var scan: Int = 0

    mutating func load(_ url: URL, scan command: Int) -> URL? {
        guard target != url || scan != command else { return nil }
        target = url
        scan = command
        return url
    }
}
