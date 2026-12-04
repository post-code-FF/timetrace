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
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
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
    private String deviceLabels = "";
    private LocalDate day = LocalDate.now();
    private TextView status;
    private TextView address;
    private TextView code;
    private TextView date;
    private TextView total;
    private TextView apps;
    private Button toggle;
    private Button invite;
    private LinearLayout selector;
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

        ScrollView scroll = new ScrollView(this);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(20), dp(16), dp(20), dp(24));
        scroll.addView(content);
        setContentView(scroll);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            scroll.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets bars = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return insets;
            });
            scroll.requestApplyInsets();
        }
        TextView title = text("TimeTrace", 30);
        content.addView(title);
        status = text("", 17);
        content.addView(status);
        address = text("", 14);
        content.addView(address);
        TextView pairingHelp = text("На других устройствах откройте «Синхронизация» в TimeTrace "
                + "и введите код. Подключите телефон и компьютер к одной локальной сети.", 16);
        content.addView(pairingHelp);

        invite = button("Получить код подключения", ignored -> showCode());
        content.addView(invite);
        code = text("", 23);
        code.setTextIsSelectable(true);
        code.setVisibility(View.GONE);
        content.addView(code);
        toggle = button("", ignored -> toggleHub());
        content.addView(toggle);

        LinearLayout dates = new LinearLayout(this);
        dates.setGravity(Gravity.CENTER_VERTICAL);
        dates.addView(button("‹", ignored -> changeDay(-1)));
        date = text("", 19);
        date.setGravity(Gravity.CENTER);
        dates.addView(date, new LinearLayout.LayoutParams(0, -2, 1));
        dates.addView(button("›", ignored -> changeDay(1)));
        content.addView(dates);

        HorizontalScrollView devices = new HorizontalScrollView(this);
        selector = new LinearLayout(this);
        devices.addView(selector);
        content.addView(devices);
        total = text("", 23);
        content.addView(total);
        apps = text("", 16);
        apps.setTextIsSelectable(true);
        content.addView(apps);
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

    private void toggleHub() {
        if (HubService.enabled(this)) {
            unbindHub();
            HubService.enable(this, false);
            code.setVisibility(View.GONE);
        } else {
            HubService.enable(this, true);
            connectHub();
        }
        refresh();
    }

    private void showCode() {
        if (hub == null) return;
        String digits = hub.invite();
        if (digits == null) return;
        code.setText(String.join(" ", digits.substring(0, 6), digits.substring(6, 12),
                digits.substring(12, 18), digits.substring(18)) + "\nКод действует 5 минут.");
        code.setVisibility(View.VISIBLE);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED && !HubService.settings(this).getBoolean("asked", false)) {
            HubService.settings(this).edit().putBoolean("asked", true).apply();
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
    }

    private void changeDay(int offset) {
        LocalDate next = day.plusDays(offset);
        if (!next.isAfter(LocalDate.now())) day = next;
        refresh();
    }

    private void refresh() {
        if (!visible) return;
        boolean enabled = HubService.enabled(this);
        status.setText(enabled ? (hub == null ? "Запуск центра…" : hub.status()) : "Центр остановлен");
        toggle.setText(enabled ? "Остановить синхронизацию" : "Включить синхронизацию");
        invite.setEnabled(enabled && hub != null && hub.status().equals("Центр синхронизации включён"));
        address.setText(enabled ? localAddresses() : "");
        date.setText(day.format(DateTimeFormatter.ofPattern("d MMMM uuuu", new Locale("ru"))));
        if (loading) return;
        loading = true;
        String requestedDevice = selected;
        LocalDate requestedDay = day;
        reader.execute(() -> load(requestedDay, requestedDevice));
    }

    private void load(LocalDate requestedDay, String requestedDevice) {
        try {
            List<JSONObject> sources = database.devices();
            ZoneId zone = ZoneId.systemDefault();
            long start = requestedDay.atStartOfDay(zone).toInstant().toEpochMilli();
            long end = requestedDay.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli();
            long active = database.totals(sources, requestedDevice, "p", start, end).getOrDefault("active", 0L);
            List<Map.Entry<String, Long>> byApp = new ArrayList<>(
                    database.totals(sources, requestedDevice, "a", start, end).entrySet());
            byApp.sort((a, b) -> Long.compare(b.getValue(), a.getValue()));
            ui.post(() -> {
                loading = false;
                if (!visible) return;
                updateDeviceButtons(sources);
                if (!requestedDay.equals(day) || !java.util.Objects.equals(requestedDevice, selected)) {
                    refresh();
                    return;
                }
                total.setText("Экранное время   " + duration(active));
                if (sources.isEmpty()) {
                    apps.setText("Подключённые устройства появятся здесь.");
                    return;
                }
                List<String> lines = new ArrayList<>();
                for (Map.Entry<String, Long> row : byApp) {
                    lines.add(row.getKey() + "   " + duration(row.getValue()));
                }
                apps.setText(String.join("\n", lines));
            });
        } catch (RuntimeException | JSONException e) {
            ui.post(() -> {
                loading = false;
                apps.setText("Не удалось прочитать историю TimeTrace");
            });
        }
    }

    private void updateDeviceButtons(List<JSONObject> sources) {
        StringBuilder labels = new StringBuilder(String.valueOf(selected));
        for (JSONObject source : sources) labels.append(source.optString("id"))
                .append(source.optString("name")).append(source.optString("os"));
        if (labels.toString().equals(deviceLabels)) return;
        deviceLabels = labels.toString();
        selector.removeAllViews();
        if (sources.isEmpty()) return;
        addDeviceButton("Все", null);
        for (JSONObject source : sources) {
            addDeviceButton(source.optString("name") + " · " + source.optString("os"), source.optString("id"));
        }
    }

    private void addDeviceButton(String label, String id) {
        Button button = button(label, ignored -> {
            selected = id;
            refresh();
        });
        button.setEnabled(!java.util.Objects.equals(id, selected));
        selector.addView(button);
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

    private static String duration(long ms) {
        long seconds = ms / 1000;
        return String.format(Locale.ROOT, "%d:%02d:%02d", seconds / 3600, (seconds / 60) % 60, seconds % 60);
    }

    private int dp(int px) { return Math.round(px * getResources().getDisplayMetrics().density); }

    private TextView text(String value, int size) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setPadding(0, dp(6), 0, dp(6));
        return view;
    }

    private Button button(String label, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setOnClickListener(action);
        return button;
    }
}
