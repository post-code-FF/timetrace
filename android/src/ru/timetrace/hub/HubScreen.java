package ru.timetrace.hub;

import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** Presentation only. MainActivity owns the service, selection and refresh cycle. */
final class HubScreen {
    private final MainActivity host;
    private final int bg, panel, ink, muted, line, soft, accent, tint;
    private final LinearLayout selector, devices, summary, graph, list;
    private final ScrollView timeline, sync;
    private final Button invite, toggle, next, dayTab, syncTab;
    private final TextView state, address, code, date, total, help;
    private final View indicator;
    private String previousDevices = "";
    private String previousSelection;
    private boolean syncing;
    private final boolean compact;

    HubScreen(MainActivity activity, boolean startOnSync) {
        host = activity;
        Configuration config = host.getResources().getConfiguration();
        compact = config.screenWidthDp / config.fontScale < 300;
        boolean dark = (config.uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        bg = dark ? 0xff101117 : 0xfff3f4fa;
        panel = dark ? 0xff1a1b25 : 0xffffffff;
        ink = dark ? 0xfff5f5ff : 0xff191b28;
        muted = dark ? 0xffabaec3 : 0xff62677c;
        line = dark ? 0xff30313f : 0xffdfe1ea;
        soft = dark ? 0xff282935 : 0xffeef0f7;
        accent = dark ? 0xffb49aff : 0xff6342ca;
        tint = dark ? 0xff332a50 : 0xffede8ff;
        LinearLayout root = column();
        root.setBackgroundColor(bg);
        host.getWindow().setStatusBarColor(bg);
        host.getWindow().setNavigationBarColor(panel);
        host.getWindow().getDecorView().setSystemUiVisibility(dark ? 0 :
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        if (Build.VERSION.SDK_INT >= 30) {
            host.getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets bars = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return insets;
            });
        }
        LinearLayout header = row();
        header.setPadding(dp(16), dp(12), dp(16), dp(6));
        ImageView logo = new ImageView(host);
        logo.setImageResource(host.getApplicationInfo().icon);
        header.addView(logo, dp(36), dp(36));
        TextView brand = label("TimeTrace", compact ? 17 : 20, ink, true);
        brand.setPadding(dp(8), 0, dp(6), 0);
        header.addView(brand);
        header.addView(new View(host), new LinearLayout.LayoutParams(0, 1, 1));
        indicator = new View(host);
        header.addView(indicator, dp(8), dp(8));
        state = label("", 13, muted, false);
        state.setPadding(dp(7), 0, 0, 0);
        state.setGravity(Gravity.END);
        header.addView(state, WRAP_CONTENT, WRAP_CONTENT);
        root.addView(header);
        timeline = page(root);
        sync = page(root);

        LinearLayout day = content(timeline, "Таймлайн");
        LinearLayout picker = row();
        picker.setBackground(box(panel, 13, line));
        Button prev = arrow(false);
        next = arrow(true);
        date = label("", 15, ink, true);
        date.setGravity(Gravity.CENTER);
        date.setCompoundDrawables(icon("calendar", muted, 18), null, null, null);
        date.setCompoundDrawablePadding(dp(8));
        picker.setGravity(Gravity.CENTER);
        picker.addView(prev, dp(48), dp(48));
        picker.addView(new View(host), new LinearLayout.LayoutParams(0, 1, 1));
        date.setMaxWidth(dp(Math.min(190, config.screenWidthDp - 130)));
        picker.addView(date);
        picker.addView(new View(host), new LinearLayout.LayoutParams(0, 1, 1));
        picker.addView(next, dp(48), dp(48));
        add(day, picker, 0);
        HorizontalScrollView strip = new HorizontalScrollView(host);
        strip.setHorizontalScrollBarEnabled(false);
        selector = row();
        strip.addView(selector);
        add(day, strip, 10);
        graph = card(day);
        summary = card(day);
        total = label("", 17, ink, true);
        LinearLayout time = row();
        TextView caption = label("Экранное время", 15, muted, false);
        caption.setCompoundDrawables(icon("monitor", dark ? DayTimeline.ACTIVE : 0xff159976, 20), null, null, null);
        caption.setCompoundDrawablePadding(dp(8));
        time.addView(caption, flex());
        time.addView(total);
        add(summary, time, 0);
        divider(summary, 16);
        add(summary, label("Приложения", 18, ink, true), 16);
        list = column();
        add(summary, list, 6);

        LinearLayout settings = content(sync, "Синхронизация");
        LinearLayout center = card(settings);
        LinearLayout heading = row();
        heading.addView(badge("sync"), dp(42), dp(42));
        LinearLayout details = column();
        details.setPadding(dp(12), 0, 0, 0);
        add(details, label("Центр синхронизации", 17, ink, true), 0);
        address = label("", 14, muted, false);
        address.setTextIsSelectable(true);
        add(details, address, 3);
        heading.addView(details, flex());
        add(center, heading, 0);
        divider(center, 16);
        help = label("", 15, muted, false);
        help.setLineSpacing(dp(2), 1);
        add(center, help, 14);
        code = label("", 21, ink, true);
        code.setTypeface(Typeface.MONOSPACE);
        code.setAutoSizeTextTypeUniformWithConfiguration(14, 21, 1, android.util.TypedValue.COMPLEX_UNIT_SP);
        code.setMaxLines(2);
        code.setTextIsSelectable(true);
        code.setGravity(Gravity.CENTER);
        code.setLineSpacing(dp(4), 1);
        code.setPadding(dp(8), dp(12), dp(8), dp(12));
        code.setBackground(box(tint, 12, 0));
        code.setVisibility(View.GONE);
        add(center, code, 14);
        invite = button("Получить код подключения", v -> host.showCode());
        style(invite, true);
        add(center, invite, 16);
        toggle = button("", v -> host.toggleHub());
        add(center, toggle, 10);

        LinearLayout computers = card(settings);
        add(computers, label("Устройства", 18, ink, true), 0);
        devices = column();
        add(computers, devices, 4);

        divider(root, 0);
        LinearLayout nav = row();
        nav.setBackgroundColor(panel);
        nav.setPadding(dp(12), dp(8), dp(12), dp(8));
        dayTab = button("Таймлайн", v -> show(false));
        syncTab = button("Синхронизация", v -> show(true));
        nav.addView(dayTab, flex());
        nav.addView(syncTab, flex());
        root.addView(nav);
        show(startOnSync);
        host.setContentView(root);
        root.requestApplyInsets();
    }

    private ScrollView page(LinearLayout root) {
        ScrollView scroll = new ScrollView(host);
        scroll.setVerticalScrollBarEnabled(false);
        root.addView(scroll, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1));
        return scroll;
    }

    private LinearLayout content(ScrollView scroll, String title) {
        LinearLayout page = column();
        int pad = dp(Math.max(14, (host.getResources().getConfiguration().screenWidthDp - 680) / 2));
        page.setPadding(pad, dp(12), pad, dp(22));
        TextView h = label(title, 27, ink, true);
        h.setLetterSpacing(-0.025f);
        h.setPadding(0, 0, 0, dp(14));
        add(page, h, 0);
        scroll.addView(page);
        return page;
    }

    boolean onSyncPage() { return syncing; }

    private void show(boolean isSync) {
        syncing = isSync;
        sync.setVisibility(isSync ? View.VISIBLE : View.GONE);
        timeline.setVisibility(isSync ? View.GONE : View.VISIBLE);
        tab(dayTab, "timeline", !isSync);
        tab(syncTab, "sync", isSync);
    }

    private void tab(Button button, String glyph, boolean selected) {
        button.setPadding(dp(2), dp(7), dp(2), dp(7));
        button.setTextSize(compact ? 12 : 13);
        button.setSelected(selected);
        button.setTextColor(selected ? accent : muted);
        button.setCompoundDrawables(null, icon(glyph, selected ? accent : muted, 22), null, null);
        button.setCompoundDrawablePadding(dp(4));
        button.setBackground(ripple(selected ? tint : panel, 0));
    }

    void update(boolean enabled, String status, boolean ready, String ip, LocalDate day) {
        String title = ready ? "Центр включён" : !enabled ? "Центр выключен"
                : status.startsWith("Запуск") ? "Запуск…" : "Нет связи";
        if (compact && title.startsWith("Центр ")) title = ready ? "Включён" : "Выключен";
        if (!title.contentEquals(state.getText())) {
            state.setContentDescription(status);
            state.setText(title);
            indicator.setBackground(box(ready ? DayTimeline.ACTIVE : enabled ? DayTimeline.IDLE : muted, 6, 0));
            toggle.setText(enabled ? "Остановить синхронизацию" : "Включить синхронизацию");
            style(toggle, !enabled);
            invite.setVisibility(ready ? View.VISIBLE : View.GONE);
            if (!enabled) hideCode();
        }
        String info = ready && !ip.isEmpty() ? ip : status;
        if (!info.contentEquals(address.getText())) address.setText(info);
        updateHelp(enabled);
        boolean today = day.equals(LocalDate.now());
        next.setEnabled(!today);
        next.setAlpha(today ? .4f : 1f);
        String format = compact ? "d MMM uuuu" : today ? "'Сегодня,' d MMMM" : "d MMMM uuuu";
        date.setText(day.format(DateTimeFormatter.ofPattern(format,
                new Locale("ru"))));
    }

    private void updateHelp(boolean enabled) {
        String message = !enabled ? "Включите центр, чтобы компьютеры могли обмениваться историей через этот телефон."
                : code.getVisibility() == View.VISIBLE
                ? "Введите код на компьютере в разделе «Синхронизация». Код действует 5 минут."
                : "Подключите телефон и компьютер к одной сети. На компьютере откройте «Синхронизация» в TimeTrace и введите код.";
        if (!message.contentEquals(help.getText())) help.setText(message);
    }

    void showCode(String digits) {
        code.setText(digits.substring(0, 6) + " " + digits.substring(6, 12) + "\n"
                + digits.substring(12, 18) + " " + digits.substring(18));
        code.setVisibility(View.VISIBLE);
        invite.setText("Получить новый код");
        updateHelp(true);
    }

    void hideCode() {
        code.setVisibility(View.GONE);
        code.setText("");
        invite.setText("Получить код подключения");
    }

    void devices(List<JSONObject> sources, String selected) {
        StringBuilder labels = new StringBuilder("devices");
        for (JSONObject device : sources) labels.append(device.optString("id"))
                .append(device.optString("name")).append(device.optString("os"));
        String key = labels.toString();
        boolean changed = !key.equals(previousDevices);
        if (!changed && Objects.equals(previousSelection, selected)) return;
        previousDevices = key;
        previousSelection = selected;
        selector.removeAllViews();
        if (changed) devices.removeAllViews();
        if (sources.isEmpty()) {
            add(devices, label("После подключения здесь появятся ваши компьютеры.", 15, muted, false), 8);
            return;
        }
        chip("Все", null, selected);
        for (JSONObject device : sources) {
            String title = device.optString("name") + " · " + device.optString("os");
            String id = device.optString("id");
            chip(title, id, selected);
            if (changed) {
                divider(devices, 10);
                Button computer = button(title, v -> {
                    host.choose(id);
                    show(false);
                });
                computer.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
                computer.setPadding(0, dp(6), 0, dp(6));
                computer.setCompoundDrawables(icon("monitor", accent, 20), null, icon("right", muted, 18), null);
                computer.setCompoundDrawablePadding(dp(12));
                computer.setBackground(ripple(panel, 0));
                add(devices, computer, 6);
            }
        }
    }

    private void chip(String title, String id, String selected) {
        boolean active = Objects.equals(id, selected);
        Button choice = button(title, v -> host.choose(id));
        choice.setSelected(active);
        choice.setTextColor(active ? accent : ink);
        choice.setBackground(ripple(active ? tint : panel, active ? accent : line));
        choice.setMaxWidth(dp(280));
        choice.setSingleLine();
        choice.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        p.rightMargin = dp(8);
        selector.addView(choice, p);
        if (active) {
            choice.addOnLayoutChangeListener((v, left, top, right, bottom, oldL, oldT, oldR, oldB) -> {
                HorizontalScrollView strip = (HorizontalScrollView) selector.getParent();
                strip.post(() -> strip.scrollTo((left + right - strip.getWidth()) / 2, 0));
            });
        }
    }

    void history(DayTimeline model, List<Map.Entry<String, Long>> apps, long active, boolean empty) {
        total.setText(duration(active));
        graph.removeAllViews();
        add(graph, label("Активность за день", 18, ink, true), 0);
        if (model.tracks.isEmpty()) {
            add(graph, label(empty ? "Подключите компьютер в разделе «Синхронизация», чтобы увидеть активность."
                    : "За этот день нет данных.", 15, muted, false), 12);
            summary.setVisibility(View.GONE);
            return;
        }
        summary.setVisibility(View.VISIBLE);
        LinearLayout legend = row();
        legend.addView(legend("Активность", DayTimeline.ACTIVE));
        legend.addView(legend("Простой", DayTimeline.IDLE));
        legend.addView(legend("Сон", DayTimeline.SLEEP));
        add(graph, legend, 10);
        add(graph, model.chart(host, ink, muted, soft), 16);
        list.removeAllViews();
        long sum = 0;
        for (Map.Entry<String, Long> row : apps) sum += row.getValue();
        for (Map.Entry<String, Long> row : apps) {
            String name = row.getKey();
            appRow(name, row.getValue(), sum, model.icons.get(name), model.colors.get(name));
        }
        if (apps.isEmpty()) add(list, label("Нет записей о приложениях", 14, muted, false), 8);
    }

    void error() {
        graph.removeAllViews();
        add(graph, label("Не удалось прочитать историю TimeTrace", 15, muted, false), 0);
        summary.setVisibility(View.GONE);
    }

    private void appRow(String name, long ms, long sum, Bitmap icon, int color) {
        if (list.getChildCount() != 0) divider(list, 4);
        LinearLayout item = row();
        item.setPadding(0, dp(9), 0, dp(9));
        if (icon == null) {
            TextView initial = label(name.substring(0, name.offsetByCodePoints(0, 1)).toUpperCase(Locale.ROOT),
                    17, ink, true);
            initial.setGravity(Gravity.CENTER);
            initial.setBackground(box((color & 0x00ffffff) | 0x34000000, 10, 0));
            item.addView(initial, dp(36), dp(36));
        } else {
            ImageView image = new ImageView(host);
            image.setBackground(box(soft, 10, 0));
            image.setPadding(dp(5), dp(5), dp(5), dp(5));
            image.setImageBitmap(icon);
            item.addView(image, dp(36), dp(36));
        }
        LinearLayout details = column();
        details.setPadding(dp(12), 0, dp(12), 0);
        TextView app = label(name, 15, ink, true);
        app.setTextIsSelectable(true);
        add(details, app, 0);
        float fraction = sum > 0 ? (float) ms / sum : 0;
        LinearLayout bar = row();
        bar.setBackground(box(soft, 4, 0));
        bar.setWeightSum(1);
        View fill = new View(host);
        fill.setBackground(box(color, 4, 0));
        bar.addView(fill, new LinearLayout.LayoutParams(0, dp(6), fraction));
        add(details, bar, 7);
        item.addView(details, flex());
        LinearLayout values = column();
        values.setGravity(Gravity.END);
        values.addView(label(duration(ms), 15, ink, true));
        values.addView(label(String.format(new Locale("ru"), "%.1f%%", fraction * 100), 12, muted, false));
        item.addView(values);
        add(list, item, 0);
    }

    private static String duration(long ms) {
        long seconds = ms / 1000;
        return String.format(Locale.ROOT, "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60);
    }

    private TextView legend(String title, int color) {
        TextView view = label(title, compact ? 11 : 12, muted, false);
        Drawable dot = box(color, 5, 0);
        dot.setBounds(0, 0, dp(8), dp(8));
        view.setCompoundDrawables(dot, null, null, null);
        view.setCompoundDrawablePadding(dp(5));
        view.setPadding(0, 0, dp(compact ? 6 : 12), 0);
        return view;
    }

    private LinearLayout card(LinearLayout parent) {
        LinearLayout layout = column();
        layout.setBackground(box(panel, 18, line));
        layout.setPadding(dp(16), dp(16), dp(16), dp(16));
        add(parent, layout, parent.getChildCount() == 1 ? 0 : 14);
        return layout;
    }

    private TextView label(String value, int size, int color, boolean bold) {
        TextView view = new TextView(host);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        return view;
    }

    private Button arrow(boolean forward) {
        Button result = button("", v -> host.changeDay(forward ? 1 : -1));
        result.setContentDescription(forward ? "Следующий день" : "Предыдущий день");
        result.setPadding(dp(14), 0, dp(14), 0);
        result.setCompoundDrawables(icon(forward ? "right" : "left", muted, 20), null, null, null);
        result.setBackground(ripple(panel, 0));
        return result;
    }

    private Button button(String text, View.OnClickListener action) {
        Button result = new Button(host);
        result.setAllCaps(false);
        result.setTextSize(15);
        result.setLetterSpacing(0);
        result.setTextColor(ink);
        result.setText(text);
        result.setMinWidth(0);
        result.setMinHeight(dp(48));
        result.setStateListAnimator(null);
        result.setPadding(dp(12), dp(8), dp(12), dp(8));
        result.setOnClickListener(action);
        return result;
    }

    private void style(Button button, boolean primary) {
        button.setBackground(ripple(primary ? accent : panel, primary ? 0 : line));
        button.setTextColor(primary ? panel : ink);
    }

    private LinearLayout row() {
        LinearLayout layout = new LinearLayout(host);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    private LinearLayout column() {
        LinearLayout layout = new LinearLayout(host);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }

    private LinearLayout.LayoutParams flex() {
        return new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1);
    }

    private void add(LinearLayout parent, View child, int margin) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        p.topMargin = dp(margin);
        parent.addView(child, p);
    }

    private void divider(LinearLayout parent, int margin) {
        View divider = new View(host);
        divider.setBackgroundColor(line);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(MATCH_PARENT, 1);
        p.topMargin = dp(margin);
        parent.addView(divider, p);
    }

    private GradientDrawable box(int color, int radius, int stroke) {
        GradientDrawable box = new GradientDrawable();
        box.setColor(color);
        box.setCornerRadius(dp(radius));
        if (stroke != 0) box.setStroke(dp(1), stroke);
        return box;
    }

    private Drawable ripple(int color, int border) {
        return new RippleDrawable(ColorStateList.valueOf(0x339975ff), box(color, 12, border), null);
    }

    private int dp(int value) {
        return Math.round(value * host.getResources().getDisplayMetrics().density);
    }

    private ImageView badge(String name) {
        ImageView view = new ImageView(host);
        view.setImageDrawable(icon(name, accent, 24));
        view.setBackground(box(tint, 12, 0));
        view.setPadding(dp(9), dp(9), dp(9), dp(9));
        return view;
    }

    private Drawable icon(String name, int color, int size) {
        int side = dp(size);
        Bitmap bitmap = Bitmap.createBitmap(side, side, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(bitmap);
        c.scale(side / 24f, side / 24f);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setColor(color);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(1.8f);
        p.setStrokeCap(Paint.Cap.ROUND);
        p.setStrokeJoin(Paint.Join.ROUND);
        switch (name) {
            case "timeline":
                c.drawRect(3, 5, 15, 9, p);
                c.drawRect(9, 15, 21, 19, p);
                c.drawLines(new float[]{6,2,6,5,6,9,6,22}, p);
                break;
            case "sync":
                c.drawArc(3, 3, 21, 21, 194, 143, false, p);
                c.drawArc(3, 3, 21, 21, 14, 143, false, p);
                c.drawLines(new float[]{21,3,21,9,21,9,15,9,3,21,3,15,3,15,9,15}, p);
                break;
            case "monitor":
                c.drawRoundRect(2, 3, 22, 17, 2, 2, p);
                c.drawLines(new float[]{12,17,12,21,7,21,17,21}, p);
                break;
            case "calendar":
                c.drawRoundRect(3, 5, 21, 21, 2, 2, p);
                c.drawLines(new float[]{3,10,21,10,8,3,8,7,16,3,16,7}, p);
                break;
            default:
                if ("right".equals(name)) c.rotate(180, 12, 12);
                c.drawLines(new float[]{15,6,9,12,9,12,15,18}, p);
        }
        Drawable icon = new android.graphics.drawable.BitmapDrawable(host.getResources(), bitmap);
        icon.setBounds(0, 0, side, side);
        return icon;
    }
}
