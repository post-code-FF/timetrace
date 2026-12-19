package ru.timetrace.hub;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

final class HubDatabase extends SQLiteOpenHelper {
    private static final String[] STREAMS = {"p", "a"};
    static final int BATCH_SIZE = 256;
    private static final int MAX_ICONS = 128;
    private static final int ICON_ENCODED_SIZE = 24 * 24 * 4 * 4 / 3;
    private static final Pattern REVISION = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern PIXELS = Pattern.compile("[A-Za-z0-9+/]{" + ICON_ENCODED_SIZE + "}");

    HubDatabase(Context context) {
        super(context, "timetrace-lan.db", null, 3);
        setWriteAheadLoggingEnabled(true);
    }

    @Override public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
                + "os TEXT NOT NULL, observed INTEGER NOT NULL, live TEXT NOT NULL, token TEXT NOT NULL)");
        db.execSQL("CREATE TABLE history (device TEXT NOT NULL, kind TEXT NOT NULL, id INTEGER NOT NULL, "
                + "start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, label TEXT NOT NULL, "
                + "PRIMARY KEY (device, kind, id))");
        db.execSQL("CREATE INDEX history_by_end ON history(device, kind, end_ts)");
        createIconTable(db);
        createRelay(db);
    }

    @Override public void onUpgrade(SQLiteDatabase db, int previous, int next) {
        if (previous < 2) createIconTable(db);
        if (previous < 3) createRelay(db);
    }

    private void createRelay(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE relay (revision INTEGER PRIMARY KEY, owner TEXT NOT NULL, "
                + "stream TEXT NOT NULL, cursor INTEGER NOT NULL, packet TEXT NOT NULL, "
                + "UNIQUE(owner,stream,cursor))");
    }

    JSONObject metadataCursors(String owner) throws JSONException {
        JSONObject known = new JSONObject();
        try (Cursor rows = getReadableDatabase().rawQuery(
                "SELECT stream,MAX(cursor) FROM relay WHERE owner=? GROUP BY stream", new String[]{owner})) {
            while (rows.moveToNext()) known.put(owner+"/"+rows.getString(0), rows.getLong(1));
        }
        return known;
    }

    void savePacket(String owner, JSONObject packet) throws JSONException {
        CategoryRelay.validate(owner, packet);
        getWritableDatabase().execSQL("INSERT OR IGNORE INTO relay(owner,stream,cursor,packet) VALUES(?,?,?,?)",
                new Object[]{owner, packet.getString("stream"), packet.getLong("cursor"), packet.toString()});
    }

    Cursor packets(String recipient) {
        return getReadableDatabase().rawQuery(
                "SELECT owner,stream,cursor,packet FROM relay WHERE owner<>? ORDER BY revision",
                new String[]{recipient});
    }

    private void createIconTable(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE icons (device TEXT PRIMARY KEY, catalog TEXT NOT NULL, revision TEXT NOT NULL)");
    }

    private void saveIcons(SQLiteDatabase db, String id, JSONObject status) throws JSONException {
        JSONObject sent = status.optJSONObject("icons");
        String revision = status.optString("icon_revision");
        if (sent == null || sent.length() == 0 || sent.length() > MAX_ICONS
                || !validIconRevision(revision)) return;
        JSONObject catalog = new JSONObject();
        JSONArray labels = sent.names();
        for (int i = 0; i < labels.length(); i++) {
            String label = labels.getString(i);
            Object value = sent.get(label);
            if (label.isEmpty() || label.codePointCount(0, label.length()) > 512 || !(value instanceof String)) {
                continue;
            }
            String pixels = (String) value;
            if (pixels.length() == ICON_ENCODED_SIZE && PIXELS.matcher(pixels).matches()) {
                catalog.put(label, pixels);
            }
        }
        if (catalog.length() == 0) return;
        String serialized = catalog.toString();
        ContentValues values = new ContentValues();
        values.put("device", id);
        values.put("catalog", serialized);
        values.put("revision", revision);
        db.replaceOrThrow("icons", null, values);
    }

    static boolean isDevice(String id) { return id.matches("[0-9a-f]{32}"); }

    static long number(Object value) throws JSONException {
        if (value instanceof Integer || value instanceof Long) {
            long result = ((Number) value).longValue();
            if (result >= 0) return result;
        }
        throw new JSONException("Invalid number");
    }

    static String label(Object value, int limit) throws JSONException {
        if (!(value instanceof String)) throw new JSONException("Invalid label");
        String label = (String) value;
        if (label.isEmpty() || label.codePointCount(0, label.length()) > limit) {
            throw new JSONException("Invalid label length");
        }
        return label;
    }

    static void validateKind(String kind) throws JSONException {
        if (!"p".equals(kind) && !"a".equals(kind)) throw new JSONException("Invalid stream");
    }

    static long validateRow(String kind, JSONArray row, long previous) throws JSONException {
        if (row.length() != 4) throw new JSONException("Invalid interval size");
        long id = number(row.get(0));
        long start = number(row.get(1));
        long end = number(row.get(2));
        String label = label(row.get(3), 512);
        if (id <= previous || end < start || ("p".equals(kind) && !label.equals("active")
                && !label.equals("idle") && !label.equals("sleep"))) {
            throw new JSONException("Invalid interval");
        }
        return id;
    }

    static void validateStatus(JSONObject status) throws JSONException {
        if (!isDevice(status.getString("id"))) throw new JSONException("Invalid identity");
        label(status.get("name"), 128);
        label(status.get("os"), 128);
        number(status.get("observed"));
        JSONObject live = status.getJSONObject("live");
        JSONArray kinds = live.names();
        if (kinds == null) return;
        for (int i = 0; i < kinds.length(); i++) {
            String kind = kinds.getString(i);
            validateKind(kind);
            validateRow(kind, live.getJSONArray(kind), 0);
        }
    }

    String token(String id) {
        try (Cursor rows = getReadableDatabase().rawQuery("SELECT token FROM devices WHERE id=?",
                new String[]{id})) {
            return rows.moveToFirst() ? rows.getString(0) : null;
        }
    }

    int deviceCount() {
        try (Cursor rows = getReadableDatabase().rawQuery("SELECT COUNT(*) FROM devices", null)) {
            return rows.moveToFirst() ? rows.getInt(0) : 0;
        }
    }

    private ContentValues deviceValues(JSONObject status) throws JSONException {
        ContentValues values = new ContentValues();
        values.put("name", status.getString("name"));
        values.put("os", status.getString("os"));
        values.put("observed", status.getLong("observed"));
        values.put("live", status.getJSONObject("live").toString());
        return values;
    }

    void pair(JSONObject status, String token) throws JSONException {
        ContentValues values = deviceValues(status);
        values.put("id", status.getString("id"));
        values.put("token", token);
        SQLiteDatabase db = getWritableDatabase();
        db.replaceOrThrow("devices", null, values);
        saveIcons(db, status.getString("id"), status);
    }

    void update(JSONObject status, String token) throws JSONException {
        String id = status.getString("id");
        SQLiteDatabase db = getWritableDatabase();
        int updated = db.update("devices", deviceValues(status),
                "id=? AND token=? AND observed<=?", new String[]{
                        id, token, Long.toString(status.getLong("observed"))
                });
        if (status.has("icons") && (updated != 0 || token.equals(token(id)))) {
            saveIcons(db, id, status);
        }
    }

    JSONObject cursors(String device) throws JSONException {
        JSONObject result = new JSONObject();
        try (Cursor rows = getReadableDatabase().rawQuery(
                "SELECT kind, MAX(id) FROM history WHERE device=? GROUP BY kind", new String[]{device})) {
            while (rows.moveToNext()) result.put(rows.getString(0), rows.getLong(1));
        }
        return result;
    }

    void apply(String device, String kind, JSONArray rows) throws JSONException {
        validateKind(kind);
        if (rows.length() > BATCH_SIZE) throw new JSONException("Too many intervals");
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransactionNonExclusive();
        try {
            long previous = 0;
            for (int i = 0; i < rows.length(); i++) {
                JSONArray row = rows.getJSONArray(i);
                previous = validateRow(kind, row, previous);
                db.execSQL("INSERT OR IGNORE INTO history VALUES (?, ?, ?, ?, ?, ?)",
                        new Object[]{device, kind, previous, row.getLong(1), row.getLong(2), row.getString(3)});
            }
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }

    List<JSONObject> devices() throws JSONException {
        List<JSONObject> devices = new ArrayList<>();
        try (Cursor rows = getReadableDatabase().rawQuery(
                "SELECT id, name, os, observed, live FROM devices ORDER BY name, os, id", null)) {
            while (rows.moveToNext()) {
                devices.add(new JSONObject().put("id", rows.getString(0)).put("name", rows.getString(1))
                        .put("os", rows.getString(2)).put("observed", rows.getLong(3))
                        .put("live", new JSONObject(rows.getString(4))));
            }
        }
        return devices;
    }

    static boolean validIconRevision(String revision) {
        return REVISION.matcher(revision).matches();
    }

    String iconRevision(String device) {
        try (Cursor rows = getReadableDatabase().rawQuery(
                "SELECT revision FROM icons WHERE device=?", new String[]{device})) {
            return rows.moveToFirst() ? rows.getString(0) : "";
        }
    }

    JSONObject icons(String device) throws JSONException {
        try (Cursor rows = getReadableDatabase().rawQuery(
                "SELECT catalog FROM icons WHERE device=?", new String[]{device})) {
            return rows.moveToFirst() ? new JSONObject(rows.getString(0)) : null;
        }
    }

    JSONArray history(String device, String kind, long cursor) throws JSONException {
        JSONArray result = new JSONArray();
        try (Cursor rows = getReadableDatabase().rawQuery(
                "SELECT id, start_ts, end_ts, label FROM history "
                        + "WHERE device=? AND kind=? AND id>? ORDER BY id LIMIT " + BATCH_SIZE,
                new String[]{device, kind, Long.toString(cursor)})) {
            while (rows.moveToNext()) {
                result.put(new JSONArray().put(rows.getLong(0)).put(rows.getLong(1))
                        .put(rows.getLong(2)).put(rows.getString(3)));
            }
        }
        return result;
    }

    Map<String, Long> totals(List<JSONObject> devices, String selection, String kind, long start, long end)
            throws JSONException {
        Map<String, Long> totals = new HashMap<>();
        SQLiteDatabase db = getReadableDatabase();
        for (JSONObject device : devices) {
            String id = device.getString("id");
            if (selection != null && !id.equals(selection)) continue;
            try (Cursor rows = db.rawQuery(
                    "SELECT label, SUM(MIN(end_ts, CAST(? AS INTEGER)) "
                            + "- MAX(start_ts, CAST(? AS INTEGER))) FROM history "
                            + "WHERE device=? AND kind=? AND start_ts<? AND end_ts>? GROUP BY label",
                    new String[]{Long.toString(end), Long.toString(start), id, kind,
                            Long.toString(end), Long.toString(start)})) {
                while (rows.moveToNext()) totals.merge(rows.getString(0), rows.getLong(1), Long::sum);
            }
            JSONArray live = device.getJSONObject("live").optJSONArray(kind);
            if (live == null) continue;
            long duration = Math.min(end, live.getLong(2)) - Math.max(start, live.getLong(1));
            if (duration <= 0) continue;
            try (Cursor row = db.rawQuery("SELECT 1 FROM history WHERE device=? AND kind=? AND id=?",
                    new String[]{id, kind, Long.toString(live.getLong(0))})) {
                if (!row.moveToFirst()) totals.merge(live.getString(3), duration, Long::sum);
            }
        }
        return totals;
    }

    static String[] streams() { return STREAMS; }
}
