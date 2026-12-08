package app.neo.mobile;

import android.content.Intent;
import android.provider.AlarmClock;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class FocusTimer {
    private static final Pattern COMMAND = Pattern.compile(
            "(?:start|set)(?: a)? (?:(?:study |focus )?timer for (\\d{1,4}) minutes?|(\\d{1,4})[- ]minutes? (?:study |focus )?timer)[.!]?",
            Pattern.CASE_INSENSITIVE);
    static Intent from(String text) {
        Matcher m = COMMAND.matcher(text.trim());
        if (!m.matches()) return null;
        int minutes = Integer.parseInt(m.group(1) != null ? m.group(1) : m.group(2));
        if (minutes < 1 || minutes > 1440) throw new IllegalArgumentException("Choose a timer between 1 and 1440 minutes.");
        return new Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, minutes * 60)
                .putExtra(AlarmClock.EXTRA_MESSAGE, "NEO focus").putExtra(AlarmClock.EXTRA_SKIP_UI, false);
    }
}
