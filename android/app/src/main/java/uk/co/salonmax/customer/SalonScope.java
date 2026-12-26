package uk.co.salonmax.customer;

import java.net.URI;


import java.util.Arrays;

/** Shared policy for first salon binding and every subsequent top-level navigation. */
public final class SalonScope {
    private SalonScope() {}
    public static boolean validCode(String code) { return code != null && code.matches("[a-zA-Z0-9_-]{1,100}"); }
    static URI parse(String value) { try { return new URI(value); } catch (Exception e) { return null; } }
    static boolean secure(URI u) {
        return u != null && "https".equals(u.getScheme()) && u.getRawUserInfo() == null && (u.getPort() == -1 || u.getPort() == 443);
    }
    static boolean trusted(URI u) { return secure(u) && "www.salonmax.co.uk".equals(u.getHost()); }
    static boolean cleanPath(URI u) {
        String raw = u.getRawPath().toLowerCase(java.util.Locale.ROOT);
        if (raw.contains("%2f") || raw.contains("%5c") || raw.contains("%25") || raw.contains("\\")) return false;
        for (String part : u.getPath().split("/", -1)) if (part.equals(".") || part.equals("..")) return false;
        return true;
    }
    public static String entryCode(String value) {
        URI u = parse(value);
        if (!trusted(u) || !cleanPath(u) || u.getRawQuery() != null || u.getRawFragment() != null) return null;
        String[] p = u.getPath().split("/", -1);
        return p.length == 4 && p[0].isEmpty() && p[1].equals("salon") && validCode(p[2]) && p[3].equals("customer-entry") ? p[2] : null;
    }
    public static boolean allows(String value, String tenant) {
        URI u = parse(value);
        if (!validCode(tenant) || !trusted(u) || !cleanPath(u)) return false;
        String path = u.getPath();
        if (Arrays.asList("/salon/privacy", "/salon/support").contains(path)) return true;
        String prefix = "/salon/" + tenant;
        if (path.equals(prefix)) return true;
        if (!path.startsWith(prefix + "/")) return false;
        String page = path.substring(prefix.length() + 1);
        return Arrays.asList("", "customer", "customer-entry", "buy", "logout", "preferences", "manifest.webmanifest").contains(page)
            || page.startsWith("customer/") || page.startsWith("activate/");
    }
    public static boolean externalCheckout(String value) {
        URI u = parse(value); return secure(u) && "checkout.stripe.com".equals(u.getHost());
    }
    public static boolean externalHelp(String value) {
        URI u = parse(value); return secure(u) && "ico.org.uk".equals(u.getHost());
    }
    public static String portal(String code) { if (!validCode(code)) throw new IllegalArgumentException(); return "https://www.salonmax.co.uk/salon/" + code + "/customer"; }
}
