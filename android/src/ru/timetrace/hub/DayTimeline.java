package ru.timetrace.hub;

import android.content.Context;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.util.Base64;
import android.view.View;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** Read-only presentation of the hub's existing intervals, one pair of tracks per device. */
final class DayTimeline {
    static final int ACTIVE = 0xff4bd7a3, IDLE = 0xffff827a, SLEEP = 0xff888fb6;
    private static final int[] COLORS = {
        0xffa48aff, 0xffff995f, 0xff60b6fa, 0xff37c7c1, 0xffed86b2, 0xffe6bc53
    };
    private static final long HOUR = 3600000L;
    private static final DateTimeFormatter CLOCK = DateTimeFormatter.ofPattern("HH:mm", Locale.ROOT);
    final Map<String, Bitmap> icons = new HashMap<>();
    final Map<String, Integer> colors = new HashMap<>();
    final List<Track> tracks = new ArrayList<>();
    private long first, last;
    private final ZoneId zone;

    private static final class Span {
        final long start, end;
        final boolean presence;
        final int color;

        Span(long start, long end, boolean presence, int color) {
            this.start = start;
            this.end = end;
            this.presence = presence;
            this.color = color;
        }
    }

    private static final class Track {
        final String name;
        final List<Span> spans = new ArrayList<>();

        Track(String name) { this.name = name; }
    }

    DayTimeline(HubDatabase db, List<JSONObject> sources, String selection, long start, long end,
                ZoneId zone, List<Map.Entry<String, Long>> apps) throws JSONException {
        this.zone = zone;
        first = end;
        last = start;
        for (Map.Entry<String, Long> row : apps) {
            colors.put(row.getKey(), COLORS[colors.size() % COLORS.length]);
        }
        for (JSONObject device : sources) {
            String id = device.getString("id");
            if (selection != null && !selection.equals(id)) continue;
            Track track = new Track(device.getString("name") + " · " + device.getString("os"));
            try (Cursor rows = db.getReadableDatabase().rawQuery(
                    "SELECT kind,start_ts,end_ts,label FROM history WHERE device=? AND start_ts<? AND end_ts>?",
                    new String[]{id, Long.toString(end), Long.toString(start)})) {
                while (rows.moveToNext()) {
                    add(track, rows.getString(0), Math.max(start, rows.getLong(1)),
                            Math.min(end, rows.getLong(2)), rows.getString(3));
                }
            }
            JSONObject live = device.getJSONObject("live");
            for (String kind : HubDatabase.streams()) {
                JSONArray interval = live.optJSONArray(kind);
                if (interval == null) continue;
                try (Cursor row = db.getReadableDatabase().rawQuery(
                        "SELECT 1 FROM history WHERE device=? AND kind=? AND id=?",
                        new String[]{id, kind, interval.getString(0)})) {
                    if (!row.moveToFirst()) {
                        add(track, kind, Math.max(start, interval.getLong(1)),
                                Math.min(end, interval.getLong(2)), interval.getString(3));
                    }
                }
            }
            if (!track.spans.isEmpty()) tracks.add(track);
            if (icons.size() < colors.size()) readIcons(db.icons(id));
        }
        if (!tracks.isEmpty()) {
            first = start + (first - start) / HOUR * HOUR;
            last = Math.min(end, start + ((last - start + HOUR - 1) / HOUR) * HOUR);
        }
    }

    private void add(Track track, String kind, long start, long end, String label) {
        if (end <= start) return;
        boolean presence = "p".equals(kind);
        int color = presence ? ("active".equals(label) ? ACTIVE : "idle".equals(label) ? IDLE : SLEEP)
                : colors.getOrDefault(label, COLORS[0]);
        track.spans.add(new Span(start, end, presence, color));
        first = Math.min(first, start);
        last = Math.max(last, end);
    }

    private void readIcons(JSONObject catalog) {
        if (catalog == null) return;
        for (String label : colors.keySet()) {
            if (icons.containsKey(label) || !catalog.has(label)) continue;
            // HubDatabase accepts only validated, fixed-size 24×24 RGBA strings.
            byte[] data = Base64.decode(catalog.optString(label), Base64.DEFAULT);
            if (data.length != 24 * 24 * 4) continue;
            int[] argb = new int[24 * 24];
            for (int i = 0, j = 0; i < argb.length; i++, j += 4) {
                argb[i] = Color.argb(data[j+3] & 255, data[j] & 255, data[j+1] & 255, data[j+2] & 255);
            }
            icons.put(label, Bitmap.createBitmap(argb, 24, 24, Bitmap.Config.ARGB_8888));
        }
    }

    View chart(Context context, int text, int muted, int empty) {
        return new View(context) {
            final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
            final float density = getResources().getDisplayMetrics().density;
            final float font = getResources().getDisplayMetrics().scaledDensity;
            final float labelHeight = 17 * font;
            final float bar = 30 * density;
            final float name = tracks.size() > 1 ? labelHeight + 4 * density : 0;

            @Override protected void onMeasure(int width, int height) {
                int h = Math.round(labelHeight + tracks.size() * (name + 2 * (bar + labelHeight + 10 * density)));
                setMeasuredDimension(MeasureSpec.getSize(width), h);
            }

            @Override protected void onDraw(Canvas canvas) {
                float w = getWidth();
                paint.setTextSize(12 * font);
                paint.setColor(muted);
                int divisions = Math.min((int)((last - first) / HOUR), w > paint.measureText("00:00") * 7 ? 4 : 2);
                for (int i = 0; i <= divisions; i++) {
                    paint.setTextAlign(i == 0 ? Paint.Align.LEFT : i == divisions ? Paint.Align.RIGHT : Paint.Align.CENTER);
                    long time = first + (last - first) * i / divisions;
                    canvas.drawText(CLOCK.format(Instant.ofEpochMilli(time).atZone(zone)), w*i/divisions, 12*font, paint);
                }
                paint.setTextAlign(Paint.Align.LEFT);
                float y = labelHeight + 6 * density;
                for (Track track : tracks) {
                    if (name > 0) {
                        paint.setColor(muted);
                        canvas.drawText(track.name, 0, y + 12 * font, paint);
                        y += name;
                    }
                    for (int lane = 0; lane < 2; lane++) {
                        paint.setColor(text);
                        canvas.drawText(lane == 0 ? "Активность" : "Приложения", 0, y + 12*font, paint);
                        y += labelHeight + 2*density;
                        Path clip = new Path();
                        clip.addRoundRect(new RectF(0, y, w, y + bar), 7*density, 7*density, Path.Direction.CW);
                        canvas.save();
                        canvas.clipPath(clip);
                        canvas.drawColor(empty);
                        for (Span s : track.spans) {
                            if (s.presence != (lane == 0)) continue;
                            paint.setColor(s.color);
                            float x = w * (s.start - first) / (last - first);
                            canvas.drawRect(x, y, Math.max(x + 1, w * (s.end - first) / (last - first)), y + bar, paint);
                        }
                        paint.setColor(0x55ffffff);
                        for (int i = 1; i < divisions; i++) {
                            float x = w*i/divisions;
                            for (float dy = 0; dy < bar; dy += 5*density)
                                canvas.drawRect(x, y+dy, x+density, y+dy+2*density, paint);
                        }
                        canvas.restore();
                        y += bar + 8*density;
                    }
                }
            }
        };
    }
}
