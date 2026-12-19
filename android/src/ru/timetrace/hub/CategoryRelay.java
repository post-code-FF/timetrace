package ru.timetrace.hub;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The hub stores original desktop operations in arrival order, including their causal parents. */
final class CategoryRelay {
    static boolean supported(String stream) {
        return "sources".equals(stream) || "changes".equals(stream) || "gameInfo".equals(stream);
    }

    static void validate(String owner, JSONObject packet) throws JSONException {
        String kind = packet.getString("stream");
        JSONArray rows = packet.getJSONArray("rows");
        long cursor = HubDatabase.number(packet.get("cursor"));
        if (!"extension".equals(packet.getString("type")) || !owner.equals(packet.getString("owner"))
                || !supported(kind) || cursor <= 0 || rows.length() < 1 || rows.length() > HubDatabase.BATCH_SIZE)
            throw new JSONException("Invalid metadata packet");
        long last = 0;
        for (int i = 0; i < rows.length(); ++i) {
            if ("changes".equals(kind)) {
                JSONObject op = rows.getJSONObject(i);
                if (!owner.equals(op.getString("origin")) || !op.getString("opId").equals(
                        owner + ":" + HubDatabase.number(op.get("seq"))) || !op.has("value")
                        || op.getJSONArray("base").length() > 128)
                    throw new JSONException("Invalid metadata origin");
                HubDatabase.label(op.get("entity"), 128);
                HubDatabase.label(op.get("field"), 32);
            } else {
                JSONArray row = rows.getJSONArray(i);
                int offset = "sources".equals(kind) ? 1 : 0;
                if (row.length() != offset + 2 || !row.getString(offset).matches("[a-f0-9]{64}"))
                    throw new JSONException("Invalid app identity");
                HubDatabase.label(row.get(offset + 1), 512);
                if (offset == 1) {
                    long id = HubDatabase.number(row.get(0));
                    if (id <= last) throw new JSONException("Invalid sequence");
                    last = id;
                }
            }
        }
        if ("sources".equals(kind) && last != cursor) throw new JSONException("Invalid cursor");
    }
}
