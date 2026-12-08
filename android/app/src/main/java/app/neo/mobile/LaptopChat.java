package app.neo.mobile;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.ArrayDeque;
import java.util.Locale;
import javax.net.ssl.*;

/** Trust only the session certificate imported by the owner; never follow redirects or use a proxy. */
final class LaptopChat {
    final String host, fingerprint;
    final int port;
    private final SSLSocketFactory tls;
    private final ArrayDeque<JSONObject> turns = new ArrayDeque<>();
    private String code;

    LaptopChat(InputStream input) throws IOException, GeneralSecurityException, JSONException {
        JSONObject pair = new JSONObject(read(input, 8192));
        host = pair.getString("host");
        port = pair.getInt("port");
        if (!(host.equals("127.0.0.1") || host.matches("(?:10|192\\.168|172\\.(?:1[6-9]|2[0-9]|3[01]))\\..+"))
                || !host.matches("(?:[0-9]{1,3}\\.){3}[0-9]{1,3}") || port < 1 || port > 65535)
            throw new IOException("Expected a private Wi-Fi IPv4 address.");
        for (String part : host.split("\\."))
            if (!Integer.toString(Integer.parseInt(part)).equals(part) || Integer.parseInt(part) > 255)
                throw new IOException("Invalid laptop IP.");
        X509Certificate cert = (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(
                new ByteArrayInputStream(pair.getString("certificate").getBytes(StandardCharsets.US_ASCII)));
        cert.checkValidity();
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(cert.getEncoded());
        StringBuilder id = new StringBuilder();
        for (int i = 0; i < 8; i++) id.append(String.format(Locale.ROOT, "%02x", digest[i]));
        fingerprint = id.toString();
        KeyStore keys = KeyStore.getInstance(KeyStore.getDefaultType());
        keys.load(null, null);
        keys.setCertificateEntry("paired-laptop", cert);
        TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        trust.init(keys);
        SSLContext ssl = SSLContext.getInstance("TLS");
        ssl.init(null, trust.getTrustManagers(), null);
        tls = ssl.getSocketFactory();
    }

    void authorize(String token) throws IOException {
        if (!token.matches("[a-f0-9]{24}")) throw new IOException("Enter the 24-character session code from the laptop.");
        code = token;
    }

    void reset() { turns.clear(); }

    String answer(String text) throws IOException, JSONException {
        if (code == null) throw new IOException("Not paired.");
        HttpsURLConnection c = (HttpsURLConnection) new URL("https", host, port, "/v1/chat").openConnection(Proxy.NO_PROXY);
        try {
            c.setSSLSocketFactory(tls);
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout(5000); c.setReadTimeout(100000);
            c.setUseCaches(false); c.setDoOutput(true); c.setRequestMethod("POST");
            c.setRequestProperty("Content-Type", "application/json"); c.setRequestProperty("Authorization", "Bearer " + code);
            byte[] data = new JSONObject().put("question", text).put("history", new JSONArray(turns)).toString().getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(data.length);
            try (OutputStream out = c.getOutputStream()) { out.write(data); }
            int status = c.getResponseCode();
            if (status != 200) throw new IOException(status == 403 ? "Session expired or code incorrect. Pair again."
                    : "Laptop chat failed (HTTP " + status + ").");
            String answer;
            try (InputStream input = c.getInputStream()) { answer = new JSONObject(read(input, 32768)).getString("answer").trim(); }
            if (answer.isEmpty()) throw new IOException("Laptop returned no answer.");
            turns.add(new JSONObject().put("role", "user").put("content", text));
            turns.add(new JSONObject().put("role", "assistant").put("content", answer.substring(0, Math.min(1600, answer.length()))));
            while (turns.size() > 4) turns.removeFirst();
            return answer;
        } finally { c.disconnect(); }
    }

    private static String read(InputStream input, int limit) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        byte[] buffer = new byte[2048];
        int n;
        while ((n = input.read(buffer)) != -1) {
            if (bytes.size() + n > limit) throw new IOException("File or reply exceeds the allowed size.");
            bytes.write(buffer, 0, n);
        }
        return bytes.toString("UTF-8");
    }
}
