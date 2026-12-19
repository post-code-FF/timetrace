package ru.timetrace.hub;

import android.os.SystemClock;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Log;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.Closeable;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.math.BigInteger;
import java.util.Arrays;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLServerSocket;
import javax.net.ssl.SSLSocket;

final class HubServer implements Closeable {
    static final int PORT = 47421;
    private static final int MAX_DEVICES = 128;
    private static final int BATCHES_PER_STREAM = 16;
    private static final int TIMEOUT = 6000;
    private static final int MAX_FRAME = 1024 * 1024;
    private static final byte[] DISCOVERY = "TIMETRACE-DISCOVER-1".getBytes(StandardCharsets.US_ASCII);
    private static final String KEY_ALIAS = "timetrace-lan-tls";
    private static final SecureRandom RANDOM = new SecureRandom();

    private final HubDatabase database;
    private final DatagramSocket udp;
    private final SSLServerSocket tcp;
    private final String hexFingerprint;
    private final String numericFingerprint;
    private final Set<String> syncing = ConcurrentHashMap.newKeySet();
    private final Set<SSLSocket> sockets = ConcurrentHashMap.newKeySet();
    private final ThreadPoolExecutor pool = new ThreadPoolExecutor(
            0, 8, 30, TimeUnit.SECONDS, new SynchronousQueue<>()
    );
    private final ScheduledThreadPoolExecutor deadlines = new ScheduledThreadPoolExecutor(1);
    private volatile boolean closed;
    private String pin = "";
    private long expires;
    private int attempts;

    HubServer(HubDatabase db) throws Exception {
        database = db;
        deadlines.setRemoveOnCancelPolicy(true);
        KeyStore keys = KeyStore.getInstance("AndroidKeyStore");
        keys.load(null);
        if (!keys.containsAlias(KEY_ALIAS)) {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore");
            // Conscrypt hashes TLS messages before asking the key to sign.
            generator.initialize(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_SIGN)
                    .setDigests(KeyProperties.DIGEST_NONE, KeyProperties.DIGEST_SHA256,
                            KeyProperties.DIGEST_SHA384, KeyProperties.DIGEST_SHA512)
                    .build());
            generator.generateKeyPair();
        }
        byte[] digest = MessageDigest.getInstance("SHA-256")
                .digest(keys.getCertificate(KEY_ALIAS).getEncoded());
        BigInteger number = new BigInteger(1, digest);
        hexFingerprint = String.format(Locale.ROOT, "%064x", number);
        numericFingerprint = String.format(Locale.ROOT, "%018d", number.mod(BigInteger.TEN.pow(18)));
        KeyManagerFactory managers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        managers.init(keys, null);
        SSLContext ssl = SSLContext.getInstance("TLS");
        ssl.init(managers.getKeyManagers(), null, RANDOM);

        tcp = (SSLServerSocket) ssl.getServerSocketFactory().createServerSocket();
        tcp.setEnabledProtocols(Arrays.stream(tcp.getSupportedProtocols())
                .filter(p -> p.equals("TLSv1.2") || p.equals("TLSv1.3")).toArray(String[]::new));
        tcp.setReuseAddress(true);
        udp = new DatagramSocket(null);
        try {
            tcp.bind(new InetSocketAddress("0.0.0.0", PORT), 8);
            udp.bind(new InetSocketAddress("0.0.0.0", PORT));
        } catch (IOException e) {
            close();
            throw e;
        }

        new Thread(this::announce, "TimetraceDiscovery").start();
        new Thread(this::accept, "TimetraceAccept").start();
    }

    synchronized String invite() {
        expires = SystemClock.elapsedRealtime() + 300_000;
        attempts = 0;
        pin = String.format(Locale.ROOT, "%06d", RANDOM.nextInt(1_000_000));
        return numericFingerprint + pin;
    }

    private synchronized boolean pair(String supplied, JSONObject device, String token)
            throws JSONException {
        if (pin.isEmpty() || SystemClock.elapsedRealtime() >= expires || attempts >= 6) return false;
        attempts++;
        if (!equal(pin, supplied)) return false;
        if (database.token(device.getString("id")) == null && database.deviceCount() >= MAX_DEVICES) {
            return false;
        }
        database.pair(device, token);
        pin = "";
        return true;
    }

    @Override public void close() {
        closed = true;
        udp.close();
        try { tcp.close(); } catch (IOException ignored) { }
        for (SSLSocket sock : sockets) closeSocket(sock);
        pool.shutdownNow();
        deadlines.shutdownNow();
    }

    private static void closeSocket(SSLSocket socket) {
        try { socket.close(); } catch (IOException ignored) { }
    }

    private void announce() {
        byte[] response = ("TIMETRACE-HUB-1 " + hexFingerprint + " " + PORT)
                .getBytes(StandardCharsets.US_ASCII);
        byte[] incoming = new byte[128];
        while (!closed) {
            try {
                DatagramPacket request = new DatagramPacket(incoming, incoming.length);
                udp.receive(request);
                if (Arrays.equals(DISCOVERY, Arrays.copyOf(incoming, request.getLength()))) {
                    udp.send(new DatagramPacket(response, response.length, request.getSocketAddress()));
                }
            } catch (IOException e) {
                if (!closed) Log.w("TimeTrace", "LAN discovery failed", e);
            }
        }
    }

    private void accept() {
        while (!closed) {
            try {
                SSLSocket conn = (SSLSocket) tcp.accept();
                sockets.add(conn);
                try {
                    pool.execute(() -> handle(conn));
                } catch (RejectedExecutionException e) {
                    sockets.remove(conn);
                    conn.close();
                }
            } catch (IOException e) {
                if (!closed) Log.w("TimeTrace", "LAN accept failed", e);
            }
        }
    }

    private static String hashToken(String token) throws Exception {
        if (!token.matches("[0-9a-f]{64}")) throw new JSONException("Invalid token");
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.US_ASCII));
        return String.format(Locale.ROOT, "%064x", new BigInteger(1, digest));
    }

    private static boolean equal(String a, String b) {
        return a != null && b != null && MessageDigest.isEqual(
                a.getBytes(StandardCharsets.UTF_8), b.getBytes(StandardCharsets.UTF_8));
    }

    private void handle(SSLSocket socket) {
        ScheduledFuture<?> deadline = null;
        try (SSLSocket conn = socket) {
            // SO_TIMEOUT only bounds reads. Close a peer that stops reading as well.
            deadline = deadlines.schedule(() -> closeSocket(socket), 60, TimeUnit.SECONDS);
            conn.setSoTimeout(TIMEOUT);
            conn.startHandshake();
            Frames frames = new Frames(conn);
            JSONObject request = frames.receive();
            if (request.getInt("v") != 1) return;
            JSONObject status = request.getJSONObject("device");
            HubDatabase.validateStatus(status);
            String owner = status.getString("id");
            String secret = hashToken(request.getString("token"));
            switch (request.getString("type")) {
                case "pair":
                    frames.send(pair(request.getString("pin"), status, secret)
                            ? message("ok") : message("error").put("reason", "pin"));
                    break;
                case "sync":
                    if (!equal(database.token(owner), secret)) {
                        frames.send(message("error").put("reason", "unpaired"));
                        return;
                    }
                    if (!syncing.add(owner)) return;
                    try {
                        sync(frames, request, status, owner, secret);
                    } finally {
                        syncing.remove(owner);
                    }
                    break;
                default:
                    break;
            }
        } catch (Exception e) {
            if (!closed) Log.d("TimeTrace", "TimeTrace connection ended", e);
        } finally {
            if (deadline != null) deadline.cancel(false);
            sockets.remove(socket);
        }
    }

    private void sync(Frames frames, JSONObject request, JSONObject status, String owner, String token)
            throws Exception {
        JSONObject cursors = request.getJSONObject("cursors");
        if (cursors.length() > MAX_DEVICES + 1) throw new JSONException("Too many cursor owners");
        JSONObject iconCursors = request.optJSONObject("icon_cursors");
        String revision = status.optString("icon_revision");
        boolean wantsIcons = iconCursors != null && HubDatabase.validIconRevision(revision)
                && !revision.equals(database.iconRevision(owner));
        JSONObject ready = message("ready").put("cursors", database.cursors(owner)).put("send_icons", wantsIcons);
        JSONArray offered = request.optJSONArray("features");
        Set<String> features = new java.util.HashSet<>();
        if (offered != null) {
            for (int i = 0; i < offered.length(); i++) {
                String feature = offered.optString(i);
                if (CategoryRelay.supported(feature)) features.add(feature);
            }
        }
        if (!features.isEmpty()) ready.put("features", new JSONArray(features))
                .put("extensions", database.metadataCursors(owner));
        frames.send(ready);
        JSONObject batch = frames.receive();
        if (wantsIcons && "icons".equals(batch.getString("type"))) {
            status.put("icons", batch.optJSONObject("icons"));
            batch = frames.receive();
        }
        for (int i = 0; ; i++) {
            if ("end".equals(batch.getString("type"))) break;
            if (i >= 2 * BATCHES_PER_STREAM || !"batch".equals(batch.getString("type"))) {
                throw new JSONException("Invalid upload");
            }
            database.apply(owner, batch.getString("kind"), batch.getJSONArray("rows"));
            batch = frames.receive();
        }
        database.update(status, token);
        for (JSONObject device : database.devices()) {
            String id = device.getString("id");
            if (id.equals(owner)) continue;
            if (iconCursors != null && !database.iconRevision(id).equals(iconCursors.optString(id))) {
                JSONObject icons = database.icons(id);
                if (icons != null) device.put("icons", icons);
            }
            frames.send(message("device").put("device", device));
            JSONObject cursorByKind = cursors.optJSONObject(id);
            for (String kind : HubDatabase.streams()) {
                long cursor = cursorByKind == null || !cursorByKind.has(kind) ? 0
                        : HubDatabase.number(cursorByKind.get(kind));
                for (int i = 0; i < BATCHES_PER_STREAM; i++) {
                    JSONArray rows = database.history(id, kind, cursor);
                    if (rows.length() == 0) break;
                    frames.send(message("batch").put("id", id).put("kind", kind).put("rows", rows));
                    cursor = rows.getJSONArray(rows.length() - 1).getLong(0);
                    if (rows.length() < HubDatabase.BATCH_SIZE) break;
                }
            }
        }
        frames.send(message("end"));
        if (features.isEmpty()) return;
        for (int i = 0; ; ++i) {
            JSONObject packet = frames.receive();
            if ("complete".equals(packet.getString("type"))) break;
            if (i >= 1023 || !features.contains(packet.getString("stream")))
                throw new JSONException("Unexpected metadata");
            database.savePacket(owner, packet);
        }
        JSONObject known = request.getJSONObject("extensions");
        int sent = 0;
        try (android.database.Cursor rows = database.packets(owner)) {
            while (sent < 256 && rows.moveToNext()) {
                String stream = rows.getString(1);
                if (!features.contains(stream)) continue;
                String key = rows.getString(0) + "/" + stream;
                if (rows.getLong(2) <= known.optLong(key, 0)) continue;
                frames.send(new JSONObject(rows.getString(3)));
                sent++;
            }
        }
        frames.send(message("complete"));
    }

    private static JSONObject message(String type) throws JSONException {
        return new JSONObject().put("type", type);
    }

    private static final class Frames {
        final SSLSocket socket;
        final DataInputStream in;
        final DataOutputStream out;

        Frames(SSLSocket conn) throws IOException {
            socket = conn;
            in = new DataInputStream(new BufferedInputStream(conn.getInputStream()));
            out = new DataOutputStream(new BufferedOutputStream(conn.getOutputStream()));
        }

        JSONObject receive() throws IOException, JSONException {
            long deadline = SystemClock.elapsedRealtime() + TIMEOUT;
            byte[] header = new byte[4];
            read(header, deadline);
            int length = java.nio.ByteBuffer.wrap(header).getInt();
            if (length <= 0 || length > MAX_FRAME) throw new IOException("Invalid frame length");
            byte[] body = new byte[length];
            read(body, deadline);
            return new JSONObject(new String(body, StandardCharsets.UTF_8));
        }

        private void read(byte[] body, long deadline) throws IOException {
            int offset = 0;
            while (offset < body.length) {
                long remaining = deadline - SystemClock.elapsedRealtime();
                if (remaining <= 0) throw new IOException("Frame timed out");
                socket.setSoTimeout((int) remaining);
                int count = in.read(body, offset, body.length - offset);
                if (count < 0) throw new IOException("Connection closed");
                offset += count;
            }
        }

        void send(JSONObject message) throws IOException {
            byte[] body = message.toString().getBytes(StandardCharsets.UTF_8);
            if (body.length > MAX_FRAME) throw new IOException("Frame too large");
            out.writeInt(body.length);
            out.write(body);
            out.flush();
        }
    }
}
