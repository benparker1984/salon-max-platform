import Foundation

func url(_ value: String) -> URL { URL(string: value)! }
let root = "https://www.salonmax.co.uk"
let link = root + "/salon/business_a/customer/link-account/" + String(repeating: "a", count: 43)
assert(SalonScope.scannedURL(link, tenant: "business_a") != nil)
assert(SalonScope.scannedURL(link, tenant: nil) != nil)
assert(SalonScope.scannedURL(link, tenant: "business_b") == nil)
for value in [link + "?next=other", link + "#other", link + "/extra", link.replacingOccurrences(of: "link-account", with: "account-card"),
              link.replacingOccurrences(of: "business_a", with: "business%5Fa"), link.replacingOccurrences(of: "https:", with: "http:")] {
    assert(SalonScope.scannedURL(value, tenant: nil) == nil)
}
assert(SalonScope.scannedCode(root + "/salon/biz_ultra_violet_2/customer-entry") == "biz_ultra_violet_2")
for value in ["biz_ultra_violet_2", "", "not a URL", "https://evil.test/salon/business_a/customer-entry",
              root + "/salon/business_a/customer/account-card", String(repeating: "x", count: 2049)] {
    assert(SalonScope.scannedCode(value) == nil)
}
assert(SalonScope.entryCode(url(root + "/salon/business_a/customer-entry")) == "business_a")
for address in ["http://www.salonmax.co.uk/salon/business_a/customer-entry",
                "https://salonmax.co.uk.evil.test/salon/business_a/customer-entry",
                root + "/salon/business_a/customer-entry?next=business_b",
                root + "/salon/business_a/customer-entry#other",
                root + "/salon/business_a/customer-entry/extra",
                root + "/salon/business_a/customer", root + "/salon/"] {
    assert(SalonScope.entryCode(url(address)) == nil, address)
}
for path in ["", "customer", "customer/top-up", "customer/history", "customer/delete-account",
             "customer/information/privacy", "preferences", "buy", "logout", "activate/token"] {
    assert(SalonScope.allows(url(root + "/salon/business_a/" + path), tenant: "business_a"), path)
}
for path in ["/salon/business_b/customer", "/salon/business_ab/customer", "/salon/",
             "/salon/business_a/login", "/salon/business_a/access", "/platform",
             "/salon/business_a/../business_b/customer", "/salon/business_a/customer%2f..%2f..%2fbusiness_b",
             "/salon/business_a/customer/%2E%2E/%2E%2E/business_b/customer"] {
    assert(!SalonScope.allows(url(root + path), tenant: "business_a"), path)
}
assert(!SalonScope.allows(url("https://evil.test/salon/business_a/customer"), tenant: "business_a"))
assert(!SalonScope.allows(url("https://user@www.salonmax.co.uk/salon/business_a/customer"), tenant: "business_a"))
assert(!SalonScope.allows(url(root + "/salon/business_a/customer"), tenant: ""))
print("Salon scope: QR parsing, tenant navigation and traversal checks passed")

assert(SalonScope.scannerAction(url(root + "/salon/business_a/customer/scan-qr"), tenant: "business_a"))
for address in [root + "/salon/business_b/customer/scan-qr", root + "/salon/business_a/customer/scan-qr?next=other",
                root + "/salon/business_a/customer/scan-qr#other", "https://evil.test/salon/business_a/customer/scan-qr"] {
    assert(!SalonScope.scannerAction(url(address), tenant: "business_a"))
}

assert(SalonScope.registrationPage(url(root + "/salon/create-account")))
assert(SalonScope.scannerAction(url(root + "/salon/scan-qr"), tenant: ""))
assert(!SalonScope.registrationPage(url(root + "/salon/business_a/customer")))
assert(!SalonScope.registrationPage(url(root + "/salon/create-account?redirect=other")))
assert(!SalonScope.scannerAction(url(root + "/salon/scan-qr"), tenant: "business_a"))

// After WebKit redirects from a linking URL to the dashboard, scanning that same
// QR must issue another load of the QR URL. Routine view updates must not reload forms.
var navigation = PortalNavigation()
assert(navigation.load(url(link), scan: 1) == url(link))
assert(navigation.load(url(link), scan: 1) == nil)
assert(navigation.load(url(link), scan: 2) == url(link))
assert(navigation.load(url(link), scan: 2) == nil)
let nextLink = link.replacingOccurrences(of: String(repeating: "a", count: 43), with: String(repeating: "b", count: 43))
assert(navigation.load(url(nextLink), scan: 3) == url(nextLink))

assert(SalonScope.courseNotificationURL(["tenant":"business_a","path":"/salon/business_a/customer/history"]) == url(root+"/salon/business_a/customer/history"))
for path in ["/salon/business_b/customer/history", "https://evil.test/", "/platform", "/salon/business_a/customer/history?next=other", "/salon/business_a/customer/%2f../history"] {
    assert(SalonScope.courseNotificationURL(["tenant":"business_a","path":path]) == nil)
}
assert(SalonScope.courseNotificationURL(["tenant":"../business_b","path":"/salon/../business_b/customer/history"]) == nil)
print("Course notification targets: account history only; cross-salon and injected URLs rejected")
