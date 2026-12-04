package ru.timetrace.hub;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.wifi.WifiManager;
import android.os.Binder;
import android.os.IBinder;
import android.util.Log;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class HubService extends Service {
    private static final String CHANNEL = "timetrace-lan";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final LocalBinder binder = new LocalBinder();
    private volatile HubServer server;
    private volatile String status = "Центр остановлен";
    private volatile boolean running;
    private HubDatabase database;
    private WifiManager.MulticastLock multicast;

    static SharedPreferences settings(Context context) {
        return context.getSharedPreferences("timetrace", Context.MODE_PRIVATE);
    }

    static boolean enabled(Context context) {
        return settings(context).getBoolean("enabled", true);
    }

    static void enable(Context context, boolean enabled) {
        settings(context).edit().putBoolean("enabled", enabled).apply();
        Intent intent = new Intent(context, HubService.class);
        if (enabled) context.startForegroundService(intent);
        else context.stopService(intent);
    }

    final class LocalBinder extends Binder {
        String status() { return status; }
        String invite() {
            HubServer current = server;
            return current == null ? null : current.invite();
        }
    }

    @Override public IBinder onBind(Intent intent) { return binder; }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (!enabled(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        NotificationManager notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel(
                CHANNEL, "Локальная синхронизация", NotificationManager.IMPORTANCE_LOW));
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        startForeground(1, new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle("TimeTrace")
                .setContentText("Локальная синхронизация включена")
                .setContentIntent(open)
                .setOngoing(true)
                .build());
        if (!running) {
            running = true;
            status = "Запуск центра…";
            worker.execute(this::startHub);
        }
        return START_STICKY;
    }

    private void startHub() {
        try {
            WifiManager wifi = getApplicationContext().getSystemService(WifiManager.class);
            if (wifi != null) {
                multicast = wifi.createMulticastLock("timetrace-discovery");
                multicast.setReferenceCounted(false);
                multicast.acquire();
            }
            database = new HubDatabase(getApplicationContext());
            server = new HubServer(database);
            status = "Центр синхронизации включён";
        } catch (Exception e) {
            status = "Не удалось запустить центр синхронизации";
            Log.e("TimeTrace", status, e);
        }
    }

    @Override public void onDestroy() {
        worker.execute(() -> {
            if (server != null) server.close();
            if (database != null) database.close();
            if (multicast != null && multicast.isHeld()) multicast.release();
            server = null;
        });
        worker.shutdown();
        super.onDestroy();
    }
}
