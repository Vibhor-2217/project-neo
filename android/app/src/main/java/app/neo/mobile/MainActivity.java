package app.neo.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.database.sqlite.SQLiteException;
import android.text.InputType;
import android.view.View;
import android.graphics.Insets;
import android.os.Bundle;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.speech.tts.Voice;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;

import java.time.Clock;
import java.io.IOException;
import java.io.InputStream;
import java.security.GeneralSecurityException;
import org.json.JSONException;
import java.util.ArrayList;
import java.util.ArrayDeque;
import java.util.Comparator;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int MIC = 1;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private LocalAssistant assistant;
    private EditText command;
    private TextView status, reply;
    private Button talk;
    private SpeechRecognizer recognizer;
    private TextToSpeech speaker;
    private boolean speakingReady, busy;
    private PhoneBrain phoneBrain; // accessed only on worker
    private LaptopChat laptop; // session-only; never stored
    private boolean laptopMode;
    private String lastAnswer = "";
    private String dictatedDraft;
    private final ArrayDeque<String> phoneTurns = new ArrayDeque<>(), laptopTurns = new ArrayDeque<>();
    private static final int PICK_LAPTOP = 2;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        getWindow().setDecorFitsSystemWindows(false);
        setContentView(R.layout.main);
        android.view.WindowInsetsController bars = getWindow().getInsetsController();
        if (bars != null) bars.setSystemBarsAppearance(
                android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
                android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
        findViewById(R.id.screen).setOnApplyWindowInsetsListener((v, insets) -> {
            Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return insets;
        });
        assistant = new LocalAssistant(getApplicationContext(), Clock.systemDefaultZone());
        command = findViewById(R.id.command);
        status = findViewById(R.id.status);
        reply = findViewById(R.id.reply);
        talk = findViewById(R.id.talk);
        reply.setText(R.string.welcome);
        status.setText(R.string.ready_voice);
        findViewById(R.id.run).setOnClickListener(v -> run(command.getText().toString()));
        command.setOnEditorActionListener((v, action, event) -> {
            if (action != EditorInfo.IME_ACTION_GO) return false;
            run(command.getText().toString());
            return true;
        });
        findViewById(R.id.tasks).setOnClickListener(v -> run("list tasks"));
        findViewById(R.id.notes).setOnClickListener(v -> run("list notes"));
        findViewById(R.id.spending).setOnClickListener(v -> run("spending this month"));
        talk.setOnClickListener(v -> {
            if (recognizer == null) listen(false);
            else { stopListening(); status.setText(R.string.cancelled); }
        });
        findViewById(R.id.voicechat).setOnClickListener(v -> listen(true));
        findViewById(R.id.mode).setOnClickListener(v -> chooseBrain());
        findViewById(R.id.read).setOnClickListener(v -> readReply());
        findViewById(R.id.more).setOnClickListener(v -> new AlertDialog.Builder(this)
                .setTitle("NEO Mobile").setItems(new String[]{"Command examples", "Privacy", "Start a new chat",
                        "Recent conversation", "Save last answer as a note", "Erase local data…"}, (dialog, item) -> {
                    if (item == 0) run("help");
                    else if (item == 1) reply.setText("Phone chat uses bundled Qwen3-0.6B on your device. "
                            + "Only a laptop chat you choose sends text and its own recent turns to the paired laptop. "
                            + "No audio, phone notes, expenses or phone-chat history are uploaded automatically. "
                            + "Chats and pairing codes are session-only. Tasks, notes and INR expenses stay in the app database. "
                            + "Voice uses the phone’s on-device recognizer and an installed offline English voice. No background listening.");
                    else if (item == 2) {
                        stopListening();
                        if (speaker != null) speaker.stop();
                        worker.execute(() -> { if (phoneBrain != null) phoneBrain.reset(); });
                        if (laptop != null) laptop.reset();
                        phoneTurns.clear(); laptopTurns.clear();
                        lastAnswer = "";
                        command.setText(""); reply.setText(R.string.welcome); status.setText("New conversation.");
                    } else if (item == 3) {
                        ArrayDeque<String> turns = laptopMode ? laptopTurns : phoneTurns;
                        new AlertDialog.Builder(this).setTitle(laptopMode ? "Recent laptop chat" : "Recent phone chat")
                                .setMessage(turns.isEmpty() ? "No messages yet." : String.join("\n\n", turns))
                                .setPositiveButton("Done", null).show();
                    } else if (item == 4) run("save that as a note");
                    else new AlertDialog.Builder(this).setTitle("Erase NEO data on this phone?")
                            .setMessage("All tasks, notes and expenses will be removed. This cannot be undone.")
                            .setNegativeButton("Cancel", null).setPositiveButton("Erase", (d, w) -> submit(true, "", false, false)).show();
                }).show());
    }

    private void run(String text) {
        boolean spoken = !text.isEmpty() && text.equals(dictatedDraft);
        dictatedDraft = null;
        submit(false, text, false, spoken);
    }

    private void setLaptopMode(boolean enabled) {
        stopListening();
        if (speaker != null) speaker.stop();
        laptopMode = enabled;
        lastAnswer = "";
        dictatedDraft = null;
        command.setText("");  // don't carry a private phone draft into a laptop chat
        ((Button) findViewById(R.id.mode)).setText(enabled ? R.string.mode_laptop : R.string.mode_phone);
        findViewById(R.id.voicechat).setVisibility(enabled ? View.GONE : View.VISIBLE);
        reply.setText(enabled ? "Laptop chat. Questions and this chat’s recent turns go only to your paired laptop. "
                + "Try “laptop status” or ask a question. Your normal task and note commands still run on the phone." : getString(R.string.welcome));
        status.setText(enabled ? "Laptop selected. Review dictated words before sending." : getString(R.string.ready_voice));
    }

    private void chooseBrain() {
        stopListening();
        new AlertDialog.Builder(this).setTitle("Choose where NEO answers")
                .setItems(new String[]{"This phone (offline)", laptop == null ? "Pair my laptop…" : "Use paired laptop",
                        "Disconnect and forget laptop"}, (d, item) -> {
                    if (item == 0) setLaptopMode(false);
                    else if (item == 2) { laptop = null; laptopTurns.clear(); setLaptopMode(false); }
                    else if (laptop != null) setLaptopMode(true);
                    else new AlertDialog.Builder(this).setTitle("Pair your laptop")
                            .setMessage("Run python -m neo.mobile_chat on your laptop. Transfer the pairing JSON it creates by USB. "
                                    + "Choose that file, then compare the certificate ID with your laptop terminal.")
                            .setNegativeButton("Cancel", null).setPositiveButton("Choose file", (dlg, which) ->
                                startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
                                        .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"), PICK_LAPTOP)).show();
                }).show();
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != PICK_LAPTOP || resultCode != RESULT_OK || data == null || data.getData() == null) return;
        android.net.Uri uri = data.getData();
        worker.execute(() -> {
            try (InputStream input = getContentResolver().openInputStream(uri)) {
                if (input == null) throw new IOException("No file selected.");
                LaptopChat candidate = new LaptopChat(input);
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    EditText code = new EditText(this);
                    code.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
                    code.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
                    code.setHint("Session code from laptop");
                    new AlertDialog.Builder(this).setTitle("Verify " + candidate.host)
                            .setMessage("Compare certificate ID " + candidate.fingerprint + " with your laptop. "
                                    + "Only if it matches, enter the session code. This enables chat, not PC commands.")
                            .setView(code).setNegativeButton("Cancel", null).setPositiveButton("Use laptop", (dlg, w) -> {
                                try {
                                    candidate.authorize(code.getText().toString().trim());
                                    laptop = candidate; setLaptopMode(true);
                                } catch (IOException e) { status.setText(e.getMessage()); }
                            }).show();
                });
            } catch (IOException | GeneralSecurityException | JSONException | SecurityException e) {
                runOnUiThread(() -> status.setText("Could not read a valid laptop pairing file. Create a fresh file on your PC."));
            }
        });
    }

    private String phoneAnswer(String text) {
        try {
            if (phoneBrain == null) phoneBrain = new PhoneBrain(ModelAsset.prepare(this).getPath(), getCacheDir().getPath());
            return phoneBrain.answer(text);
        } catch (IOException e) {
            throw new IllegalStateException("Could not prepare the bundled model. Check free space and reinstall the full update if needed.", e);
        }
    }

    private void submit(boolean erase, String text, boolean chatOnly, boolean speakAnswer) {
        if (busy) return;
        if (!erase && (text.trim().isEmpty() || text.length() > LocalAssistant.MAX_COMMAND)) {
            status.setText("Enter a message between 1 and 500 characters."); return;
        }
        stopListening();
        if (speaker != null) speaker.stop();
        if (!erase && !chatOnly) {
            try {
                Intent timer = FocusTimer.from(text);
                if (timer != null) {
                    startActivity(timer);
                    status.setText("Timer request sent to your Clock app."); return;
                }
            } catch (android.content.ActivityNotFoundException | SecurityException e) {
                status.setText("No accessible Clock app can handle this timer."); return;
            } catch (IllegalArgumentException e) { status.setText(e.getMessage()); return; }
        }
        LaptopChat destination = laptopMode ? laptop : null;
        String toSave = lastAnswer;
        busy = true;
        setControls(false);
        status.setText(destination == null ? "Working on this phone. The first AI reply needs time to load the model…"
                : "Waiting for your paired laptop…");
        worker.execute(() -> {
            String result;
            boolean ok = true;
            try {
                if (erase) {
                    assistant.erase();
                    if (phoneBrain != null) phoneBrain.reset();
                    if (laptop != null) laptop.reset();
                    result = "Local tasks, notes and expenses erased.";
                } else if (destination == null && text.trim().matches("(?i)(?:list laptop tasks|laptop status)[.!?]?"))
                    result = "This is phone mode. Select your paired laptop to request laptop information.";
                else if (!chatOnly && text.trim().matches("(?i)save (?:that|this|the (?:plan|reply)) as a note[.!]?"))
                    result = assistant.saveReply(toSave);
                else if (chatOnly) result = phoneAnswer(text);
                else result = assistant.run(text, q -> {
                    if (destination == null) return phoneAnswer(q);
                    try { return destination.answer(q); }
                    catch (IOException | JSONException e) { throw new IllegalStateException("Laptop chat unavailable. "
                            + "Check the bridge, code and Wi-Fi, or switch to This phone. No automatic fallback.", e); }
                });
            } catch (SQLiteException e) {
                ok = false;
                result = "Could not access the local database. Check free space and try again. Your data was not reset.";
            } catch (RuntimeException | LinkageError e) {
                ok = false;
                result = destination != null ? "No laptop reply. Check the bridge, pairing and Wi-Fi, or select This phone."
                        : "The on-phone AI could not finish. Free storage or close memory-heavy apps, then try Help and privacy → Start a new chat. "
                        + "No message was forwarded. Tasks and notes still work.";
            }
            String answer = result;
            boolean success = ok;
            runOnUiThread(() -> {
                if (isDestroyed() || isFinishing()) return;
                busy = false;
                setControls(true);
                if (erase) { lastAnswer = ""; phoneTurns.clear(); laptopTurns.clear(); }
                else if (success) {
                    lastAnswer = answer;
                    ArrayDeque<String> turns = destination == null ? phoneTurns : laptopTurns;
                    turns.addLast("You: " + text + "\nNeo: " + answer);
                    if (turns.size() > 5) turns.removeFirst();
                }
                reply.setText(answer);
                status.setText(success ? getString(R.string.ready) : "Request not completed.");
                if (success && (erase || text.equals(command.getText().toString()))) command.setText("");
                if (success && speakAnswer && hasWindowFocus()) readReply();
            });
        });
    }

    private void setControls(boolean enabled) {
        for (int id : new int[]{R.id.run, R.id.talk, R.id.tasks, R.id.notes, R.id.spending, R.id.more,
                R.id.read, R.id.command, R.id.voicechat, R.id.mode}) findViewById(id).setEnabled(enabled);
    }

    private void listen(boolean voiceChat) {
        stopListening();
        if (!SpeechRecognizer.isOnDeviceRecognitionAvailable(this)) {
            status.setText(R.string.no_device_voice);
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC);
            return;
        }
        if (speaker != null) speaker.stop();
        try {
            SpeechRecognizer session = SpeechRecognizer.createOnDeviceSpeechRecognizer(this);
            recognizer = session;
            session.setRecognitionListener(new RecognitionListener() {
                public void onReadyForSpeech(Bundle p) { if (recognizer == session) status.setText(R.string.listening); }
                public void onBeginningOfSpeech() {}
                public void onRmsChanged(float rms) {}
                public void onBufferReceived(byte[] bytes) {}
                public void onEndOfSpeech() { if (recognizer == session) status.setText(R.string.transcribing); }
                public void onError(int code) {
                    if (recognizer != session) return;
                    stopListening();
                    status.setText(code == SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE || code == SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED
                            ? getString(R.string.no_language) : getString(R.string.recognition_error, code));
                }
                public void onResults(Bundle b) {
                    if (recognizer != session) return;
                    ArrayList<String> words = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    stopListening();
                    if (words == null || words.isEmpty()) { status.setText(R.string.no_words); return; }
                    String draft = words.get(0);
                    if (draft.length() > LocalAssistant.MAX_COMMAND) { status.setText(R.string.too_long); return; }
                    if (voiceChat && !laptopMode) { submit(false, draft, true, true); return; }
                    dictatedDraft = draft;
                    command.setText(draft);
                    command.setSelection(command.length());
                    status.setText(R.string.review_words);
                }
                public void onPartialResults(Bundle b) {}
                public void onEvent(int type, Bundle b) {}
            });
            Locale locale = Locale.getDefault();
            Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE, locale.getLanguage().equals("en") ? locale.toLanguageTag() : "en-US")
                    .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                    .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            talk.setText(R.string.cancel_mic);
            status.setText(R.string.starting_mic);
            session.startListening(intent);
        } catch (UnsupportedOperationException | SecurityException e) {
            stopListening();
            status.setText(R.string.voice_unavailable);
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code == MIC) status.setText(grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED
                ? R.string.permission_granted : R.string.permission_denied);
    }

    private void stopListening() {
        SpeechRecognizer old = recognizer;
        recognizer = null;
        if (old != null) { old.destroy(); talk.setText(R.string.talk); }
    }

    private void readReply() {
        stopListening();
        if (speaker == null) {
            status.setText(R.string.checking_voice);
            speaker = new TextToSpeech(getApplicationContext(), code -> runOnUiThread(() -> {
                if (isDestroyed() || isFinishing() || speaker == null) return;
                speakingReady = code == TextToSpeech.SUCCESS;
                if (hasWindowFocus() && speakingReady) speakOffline();
                else status.setText(speakingReady ? R.string.voice_ready : R.string.no_engine);
            }));
        } else if (speakingReady) speakOffline();
        else status.setText(R.string.no_engine);
    }

    private void speakOffline() {
        Set<Voice> voices = speaker.getVoices();
        Voice voice = voices == null ? null : voices.stream().filter(v -> "en".equals(v.getLocale().getLanguage())
                && !v.isNetworkConnectionRequired() && (v.getFeatures() == null || !v.getFeatures().contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED)))
                .min(Comparator.comparing(v -> !v.getLocale().equals(Locale.getDefault()))).orElse(null);
        if (voice == null || speaker.setVoice(voice) != TextToSpeech.SUCCESS) {
            status.setText(R.string.no_voice); return;
        }
        String text = reply.getText().toString();
        int limit = TextToSpeech.getMaxSpeechInputLength();
        int result = speaker.speak(text.substring(0, Math.min(text.length(), limit)), TextToSpeech.QUEUE_FLUSH, null, "neo-reply");
        status.setText(result == TextToSpeech.ERROR ? R.string.speak_error :
                (text.length() > limit ? R.string.reading_part : R.string.reading));
    }

    @Override public void onStop() {
        if (recognizer != null) { stopListening(); status.setText(R.string.stopped_mic); }
        if (speaker != null) speaker.stop();
        super.onStop();
    }

    @Override public void onDestroy() {
        stopListening();
        if (speaker != null) { speaker.shutdown(); speaker = null; }
        worker.execute(() -> { if (phoneBrain != null) phoneBrain.close(); assistant.close(); });
        worker.shutdown();
        super.onDestroy();
    }
}
