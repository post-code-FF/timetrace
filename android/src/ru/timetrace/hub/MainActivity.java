package ru.timetrace.hub;

import android.Manifest;
import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService reader = Executors.newSingleThreadExecutor();
    private HubDatabase database;
    private HubService.LocalBinder hub;
    private boolean bound;
    private boolean visible;
    private boolean loading;
    private String selected;
    private LocalDate day = LocalDate.now();
    private HubScreen screen;
    private String invitation;
    private long expires;
    private String displayed;
    private final ServiceConnection service = new ServiceConnection() {
        @Override public void onServiceConnected(ComponentName name, IBinder binder) {
            hub = (HubService.LocalBinder) binder;
            refresh();
        }
        @Override public void onServiceDisconnected(ComponentName name) { hub = null; }
    };
    private final Runnable ticker = new Runnable() {
        @Override public void run() {
            refresh();
            ui.postDelayed(this, 2500);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        database = new HubDatabase(getApplicationContext());
        if (state != null) {
            selected = state.getString("device");
            day = LocalDate.parse(state.getString("date", LocalDate.now().toString()));
        }

        screen = new HubScreen(this, state == null || state.getBoolean("sync", true));
        if (state != null) {
            expires = state.getLong("expires");
            invitation = state.getString("invitation");
            if (invitation != null && SystemClock.elapsedRealtime() < expires) screen.showCode(invitation);
        }
    }

    @Override protected void onStart() {
        super.onStart();
        visible = true;
        if (HubService.enabled(this)) connectHub();
        ui.post(ticker);
    }

    @Override protected void onStop() {
        visible = false;
        ui.removeCallbacks(ticker);
        unbindHub();
        super.onStop();
    }

    @Override protected void onDestroy() {
        reader.execute(database::close);
        reader.shutdown();
        super.onDestroy();
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        state.putString("date", day.toString());
        state.putString("device", selected);
        state.putBoolean("sync", screen.onSyncPage());
        state.putString("invitation", invitation);
        state.putLong("expires", expires);
        super.onSaveInstanceState(state);
    }

    private void connectHub() {
        if (bound) return;
        Intent intent = new Intent(this, HubService.class);
        startForegroundService(intent);
        bound = bindService(intent, service, BIND_AUTO_CREATE);
    }

    private void unbindHub() {
        if (bound) {
            unbindService(service);
            bound = false;
        }
        hub = null;
    }

    void toggleHub() {
        if (HubService.enabled(this)) {
            unbindHub();
            HubService.enable(this, false);
            invitation = null;
            screen.hideCode();
        } else {
            HubService.enable(this, true);
            connectHub();
        }
        refresh();
    }

    void showCode() {
        if (hub == null) return;
        String digits = hub.invite();
        if (digits == null) return;
        invitation = digits;
        expires = SystemClock.elapsedRealtime() + 300_000;
        screen.showCode(digits);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED && !HubService.settings(this).getBoolean("asked", false)) {
            HubService.settings(this).edit().putBoolean("asked", true).apply();
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
    }

    void choose(String id) {
        selected = id;
        refresh();
    }

    void changeDay(int offset) {
        LocalDate next = day.plusDays(offset);
        if (!next.isAfter(LocalDate.now())) day = next;
        refresh();
    }

    private void refresh() {
        if (!visible) return;
        boolean enabled = HubService.enabled(this);
        String status = enabled ? (hub == null ? "Запуск центра…" : hub.status()) : "Центр остановлен";
        boolean ready = enabled && hub != null && status.equals("Центр синхронизации включён");
        if (invitation != null && SystemClock.elapsedRealtime() >= expires) {
            invitation = null;
            screen.hideCode();
        }
        screen.update(enabled, status, ready, enabled ? localAddresses() : "", day);
        if (loading) return;
        loading = true;
        String requestedDevice = selected;
        LocalDate requestedDay = day;
        String previous = displayed;
        reader.execute(() -> load(requestedDay, requestedDevice, previous));
    }

    private void load(LocalDate requestedDay, String requestedDevice, String previous) {
        try {
            List<JSONObject> sources = database.devices();
            ZoneId zone = ZoneId.systemDefault();
            long start = requestedDay.atStartOfDay(zone).toInstant().toEpochMilli();
            long end = requestedDay.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli();
            long active = database.totals(sources, requestedDevice, "p", start, end).getOrDefault("active", 0L);
            List<Map.Entry<String, Long>> byApp = new ArrayList<>(
                    database.totals(sources, requestedDevice, "a", start, end).entrySet());
            byApp.sort(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()));
            // Keep selectable labels and scroll position intact between identical polls.
            StringBuilder key = new StringBuilder().append(start).append(':').append(end)
                    .append(':').append(requestedDevice).append(':').append(active).append(byApp);
            for (JSONObject source : sources) {
                String id = source.getString("id");
                if (requestedDevice == null || requestedDevice.equals(id)) {
                    key.append(id).append(source.getString("name")).append(source.getString("os"))
                            .append(source.getLong("observed")).append(database.iconRevision(id));
                }
            }
            String revision = key.toString();
            DayTimeline timeline = revision.equals(previous) ? null
                    : new DayTimeline(database, sources, requestedDevice, start, end, zone, byApp);
            ui.post(() -> {
                loading = false;
                if (!visible) return;
                if (!requestedDay.equals(day) || !Objects.equals(requestedDevice, selected)) {
                    refresh();
                    return;
                }
                screen.devices(sources, selected);
                if (timeline != null) {
                    screen.history(timeline, byApp, active, sources.isEmpty());
                    displayed = revision;
                }
            });
        } catch (RuntimeException | JSONException e) {
            ui.post(() -> {
                loading = false;
                displayed = null;
                if (visible) screen.error();
            });
        }
    }

    private static String localAddresses() {
        List<String> addresses = new ArrayList<>();
        try {
            for (NetworkInterface network : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!network.isUp() || network.isLoopback()) continue;
                for (InetAddress ip : Collections.list(network.getInetAddresses())) {
                    if (ip instanceof Inet4Address && ip.isSiteLocalAddress()) addresses.add(ip.getHostAddress());
                }
            }
        } catch (SocketException e) {
            return "";
        }
        return addresses.isEmpty() ? "" : "IPv4  " + String.join(", ", addresses);
    }
}
