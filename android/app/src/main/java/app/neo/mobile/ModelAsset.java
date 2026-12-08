package app.neo.mobile;

import android.content.Context;
import java.io.*;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Locale;

final class ModelAsset {
    static final String NAME = "Qwen3-0.6B.litertlm";
    static final String HASH = "c5f39b4191926786c3e6668b62af4d6eb15248dfc7a5348252a9b406f33f2108";
    private static final long BYTES = 613722264;

    static synchronized File prepare(Context context) throws IOException {
        File dir = context.getNoBackupFilesDir();
        File model = new File(dir, HASH + ".litertlm");
        if (model.isFile() && model.length() == BYTES) return model;
        if (dir.getUsableSpace() < BYTES + (32L << 20))
            throw new IOException("Free at least 650 MB more storage for the on-phone model.");
        MessageDigest sha;
        try { sha = MessageDigest.getInstance("SHA-256"); }
        catch (NoSuchAlgorithmException e) { throw new AssertionError(e); }
        File part = new File(dir, NAME + ".part");
        try {
            try (InputStream raw = context.getAssets().open(NAME);
                 DigestInputStream input = new DigestInputStream(raw, sha);
                 OutputStream out = new BufferedOutputStream(new FileOutputStream(part))) {
                byte[] buffer = new byte[128 * 1024];
                int n;
                while ((n = input.read(buffer)) != -1) out.write(buffer, 0, n);
            }
            StringBuilder digest = new StringBuilder();
            for (byte b : sha.digest()) digest.append(String.format(Locale.ROOT, "%02x", b));
            if (part.length() != BYTES || !HASH.contentEquals(digest))
                throw new IOException("The bundled model failed verification. Reinstall the signed APK.");
            Files.move(part.toPath(), model.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally { Files.deleteIfExists(part.toPath()); }
        return model;
    }
}
