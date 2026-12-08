package app.neo.mobile;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** The standalone phone command set. No network, Android intents, or desktop tool dispatch. */
final class LocalAssistant extends SQLiteOpenHelper {
    interface Chat { String answer(String text); }
    static final int MAX_COMMAND = 500;
    static final String HELP = "Ask me to explain a topic or make a study plan, then ask a follow-up. "
            + "Say “save that as a note” after an answer you want to keep. To study, try “set a timer for 25 minutes”."
            + "\n\nPhone commands:\nAdd a task buy milk\nList tasks\nComplete task 1\n\n"
            + "Take a note parking is on level 2\nRead my notes\nFind notes about parking\n\n"
            + "I spent 125.50 on lunch\nSpending today\nSpending this month\n\nWhat time is it?\nWhat's the date?";
    private static final Pattern TASK = grammar("(?:add (?:a )?task|new task)\\s+(.+)");
    private static final Pattern DONE = grammar("(?:complete|finish|mark) task\\s+#?(\\d{1,18})(?: (?:as )?done)?");
    private static final Pattern NOTE = grammar("(?:take (?:a )?note|save (?:a )?note)\\s+(.+)");
    private static final Pattern SEARCH = grammar("(?:find|search) notes (?:about |for )?(.+)");
    private static final Pattern SPEND = grammar("(?:i spent|spent|log expense)\\s+(?:(?:rs\\.?|inr|₹)\\s*)?"
            + "(\\d{1,8}(?:\\.\\d{1,2})?)(?:\\s+rupees)?\\s+(?:on|for)\\s+(.+)");
    private final Clock clock;

    LocalAssistant(Context context, Clock clock) {
        super(context, "neo-local.db", null, 1);
        this.clock = clock;
    }

    @Override public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0)");
        db.execSQL("CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT NOT NULL)");
        db.execSQL("CREATE TABLE expenses (id INTEGER PRIMARY KEY, title TEXT NOT NULL, paise INTEGER NOT NULL, day TEXT NOT NULL)");
    }

    @Override public void onUpgrade(SQLiteDatabase db, int from, int to) {
        throw new IllegalStateException("No migration from " + from + " to " + to + "; local data was not reset.");
    }

    private static Pattern grammar(String pattern) {
        return Pattern.compile(pattern, Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
    }

    String run(String raw) { return run(raw, q -> "I don't have a phone command for that yet. Nothing changed. Type help for examples."); }

    String run(String raw, Chat chat) {
        if (raw.length() > MAX_COMMAND) return "Keep the command under 501 characters. Nothing changed.";
        String text = raw.trim();
        if (text.isEmpty()) return "Type a command first. Say or type help for examples.";
        if (text.codePoints().anyMatch(c -> Character.isISOControl(c) || Character.getType(c) == Character.FORMAT))
            return "Use a single line of plain text. Nothing changed.";
        String key = text.toLowerCase(Locale.ROOT).replaceFirst("[?!.]+$", "");
        if (key.equals("help") || key.equals("what can you do")) return HELP;
        if (key.equals("time") || key.equals("what time is it"))
            return LocalTime.now(clock).format(DateTimeFormatter.ofPattern("h:mm a", Locale.ENGLISH));
        if (key.equals("date") || key.equals("what's the date") || key.equals("what is the date"))
            return LocalDate.now(clock).format(DateTimeFormatter.ofPattern("EEEE, d MMMM yyyy", Locale.ENGLISH));
        Matcher m = TASK.matcher(text);
        if (m.matches()) {
            long id = add("tasks", m.group(1).trim(), null, 0);
            return "Added task #" + id + ": " + m.group(1).trim();
        }
        if (key.equals("list tasks") || key.equals("list my tasks") || key.equals("show my tasks"))
            return list("SELECT id,title FROM tasks WHERE done=0 ORDER BY id LIMIT 21", null, "No open tasks.");
        m = DONE.matcher(key);
        if (m.matches()) {
            ContentValues values = new ContentValues();
            values.put("done", 1);
            int n = getWritableDatabase().update("tasks", values, "id=? AND done=0", new String[]{m.group(1)});
            return n == 1 ? "Completed task #" + m.group(1) + "." : "No open task with that number.";
        }
        m = NOTE.matcher(text);
        if (m.matches()) {
            long id = add("notes", m.group(1).trim(), null, 0);
            return "Saved note #" + id + " on this phone.";
        }
        if (key.equals("read my notes") || key.equals("list notes") || key.equals("list my notes"))
            return list("SELECT id,title FROM notes ORDER BY id DESC LIMIT 21", null, "No notes yet.");
        m = SEARCH.matcher(text);
        if (m.matches())
            return list("SELECT id,title FROM notes WHERE instr(lower(title),lower(?))>0 ORDER BY id DESC LIMIT 21",
                    new String[]{m.group(1).trim()}, "No matching notes.");
        m = SPEND.matcher(text);
        if (m.matches()) {
            long paise = new BigDecimal(m.group(1)).movePointRight(2).longValueExact();
            if (paise == 0) return "Amount must be greater than zero. Nothing logged.";
            add("expenses", m.group(2).trim(), LocalDate.now(clock).toString(), paise);
            return "Logged " + amount(paise) + " for " + m.group(2).trim() + ".";
        }
        if (key.equals("spending today") || key.equals("spending this month")) {
            LocalDate today = LocalDate.now(clock);
            String from = key.endsWith("today") ? today.toString() : today.withDayOfMonth(1).toString();
            try (Cursor c = getReadableDatabase().rawQuery("SELECT count(*),coalesce(sum(paise),0) FROM expenses WHERE day BETWEEN ? AND ?",
                    new String[]{from, today.toString()})) {
                c.moveToFirst();
                return "Spent " + amount(c.getLong(1)) + " across " + c.getLong(0) + " expenses " + key.substring(9) + ".";
            }
        }
        return chat.answer(text);
    }

    private static String amount(long paise) { return "₹" + BigDecimal.valueOf(paise, 2).toPlainString(); }

    String saveReply(String text) {
        if (text.isEmpty()) return "There isn't an AI reply to save in this conversation yet.";
        return "Saved the reply as note #" + add("notes", text, null, 0) + " on this phone.";
    }

    private long add(String table, String title, String day, long paise) {
        ContentValues values = new ContentValues();
        values.put("title", title);
        if (day != null) {
            values.put("day", day);
            values.put("paise", paise);
        }
        return getWritableDatabase().insertOrThrow(table, null, values);
    }

    private String list(String sql, String[] args, String empty) {
        ArrayList<String> lines = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery(sql, args)) {
            while (c.moveToNext()) {
                if (lines.size() == 20) { lines.add("Showing the first 20 results."); break; }
                lines.add("#" + c.getLong(0) + "  " + c.getString(1));
            }
        }
        return lines.isEmpty() ? empty : String.join("\n", lines);
    }

    void erase() {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            for (String table : new String[]{"tasks", "notes", "expenses"}) db.delete(table, null, null);
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }
}
