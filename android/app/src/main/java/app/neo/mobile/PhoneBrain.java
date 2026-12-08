package app.neo.mobile;

import com.google.ai.edge.litertlm.Backend;
import com.google.ai.edge.litertlm.Contents;
import com.google.ai.edge.litertlm.Conversation;
import com.google.ai.edge.litertlm.ConversationConfig;
import com.google.ai.edge.litertlm.Engine;
import com.google.ai.edge.litertlm.EngineConfig;
import com.google.ai.edge.litertlm.SamplerConfig;
import com.google.ai.edge.litertlm.ThinkingConfig;
import java.util.Collections;

/** Worker-thread confined; history belongs to this conversation, not to the database or laptop. */
final class PhoneBrain implements AutoCloseable {
    private final Engine engine;
    private Conversation conversation;
    private static final String SYSTEM = "You are Neo, a helpful personal assistant running locally on the phone. "
            + "Answer the user directly in plain language. Use the preceding conversation for follow-ups. "
            + "Give concrete, realistic plans. Do not claim to have searched the web, set a reminder, or taken an action.";

    PhoneBrain(String modelPath, String cachePath) {
        engine = new Engine(new EngineConfig(modelPath, new Backend.CPU(4, null), null, null, 2048, null, cachePath));
        engine.initialize();
    }

    String answer(String text) {
        if (conversation == null) {
            conversation = engine.createConversation(new ConversationConfig(
                    Contents.Companion.of(SYSTEM), Collections.emptyList(), Collections.emptyList(),
                    new SamplerConfig(20, 0.9, 0.5, 17), false, null,
                    Collections.singletonMap("enable_thinking", false), null, false, 280, new ThinkingConfig(false)));
        }
        var result = conversation.sendMessage(text);
        String answer = result.toString().trim();
        if (answer.isEmpty()) throw new IllegalStateException("The on-device model returned no answer.");
        return answer;
    }

    void reset() {
        if (conversation != null) { conversation.close(); conversation = null; }
    }

    @Override public void close() {
        try { reset(); } finally { engine.close(); }
    }
}
