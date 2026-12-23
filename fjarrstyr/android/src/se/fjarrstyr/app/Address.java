package se.fjarrstyr.app;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Turns what the user typed into the PC's address. Accepts Tailscale addresses only. */
final class Address {
    static final int PORT = 8765;
    private static final Pattern FORM =
            Pattern.compile("(?:(https?)://)?([a-z0-9.-]+)(?::([0-9]{1,5}))?(?:/.*)?");

    private Address() {}

    /** "100.101.2.3" becomes "http://100.101.2.3:8765". Null if it is not a Tailscale address. */
    static String parse(String typed) {
        Matcher m = FORM.matcher(typed.replaceAll("\\s", "").replace(',', '.').toLowerCase(Locale.ROOT));
        if (!m.matches()) return null;
        String scheme = m.group(1), host = m.group(2), port = m.group(3);
        boolean ip = isTailscaleIp(host);
        if (!ip && !host.matches("([a-z0-9-]+\\.)+ts\\.net")) return null;
        if (port != null && (Integer.parseInt(port) < 1 || Integer.parseInt(port) > 65535)) return null;
        if ("https".equals(scheme) && !ip) return "https://" + host + (port == null ? "" : ":" + port);
        return "http://" + host + ":" + (port == null ? PORT : Integer.parseInt(port));
    }

    /** Tailscale gives every device an address in 100.64.0.0/10. */
    private static boolean isTailscaleIp(String host) {
        if (!host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")) return false;
        String[] p = host.split("\\.");
        for (String s : p) if (Integer.parseInt(s) > 255) return false;
        int second = Integer.parseInt(p[1]);
        return Integer.parseInt(p[0]) == 100 && second >= 64 && second <= 127;
    }
}
