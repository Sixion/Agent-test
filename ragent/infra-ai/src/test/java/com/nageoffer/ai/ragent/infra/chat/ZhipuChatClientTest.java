/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.nageoffer.ai.ragent.infra.chat;

import com.google.gson.JsonObject;
import com.nageoffer.ai.ragent.framework.convention.ChatMessage;
import com.nageoffer.ai.ragent.framework.convention.ChatRequest;
import com.nageoffer.ai.ragent.infra.config.AIModelProperties;
import com.nageoffer.ai.ragent.infra.model.ModelTarget;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 智谱 Chat 请求体线格式回归护栏
 * <p>
 * 曾经无条件下发 {@code thinking:{type:disabled}}，导致 glm-4.5-flash（兜底候选 glm-flash）在免费档
 * 直接返回 HTTP 429 / code 1305，兜底候选永远失败；实测关闭思考时不传该对象、glm-4-flash 响应不变。
 * 这里钉死：只有显式开启思考才下发 {@code thinking:{type:enabled}}，关闭或未指定时不带任何思考字段
 */
class ZhipuChatClientTest {

    private static final String THINKING = "thinking";
    private static final String ENABLE_THINKING = "enable_thinking";

    @Test
    void thinkingEnabledSendsEnabledObject() {
        JsonObject body = buildBody(Boolean.TRUE, true);
        assertTrue(body.has(THINKING));
        assertEquals("enabled", body.getAsJsonObject(THINKING).get("type").getAsString());
        assertFalse(body.has(ENABLE_THINKING));
    }

    @Test
    void thinkingClosedOmitsThinkingObject() {
        for (Boolean flag : new Boolean[]{Boolean.FALSE, null}) {
            JsonObject body = buildBody(flag, false);
            assertFalse(body.has(THINKING), "关闭思考时不得下发 thinking 对象（glm-4.5-flash 会 429/1305）");
            assertFalse(body.has(ENABLE_THINKING));
        }
    }

    @Test
    void streamingBodyFollowsSameRule() {
        JsonObject on = buildBody(Boolean.TRUE, true);
        assertTrue(on.get("stream").getAsBoolean());
        assertEquals("enabled", on.getAsJsonObject(THINKING).get("type").getAsString());

        JsonObject off = buildBody(Boolean.FALSE, true);
        assertTrue(off.get("stream").getAsBoolean());
        assertFalse(off.has(THINKING));
    }

    @Test
    void commonFieldsStayIntact() {
        JsonObject body = buildBody(Boolean.FALSE, false);
        assertEquals("test-model", body.get("model").getAsString());
        assertEquals(0D, body.get("temperature").getAsDouble());
        assertEquals(1, body.getAsJsonArray("messages").size());
    }

    private JsonObject buildBody(Boolean thinking, boolean stream) {
        ChatRequest request = ChatRequest.builder()
                .messages(List.of(ChatMessage.user("你好")))
                .temperature(0D)
                .thinking(thinking)
                .build();
        return new ZhipuChatClient().buildRequestBody(request, target(), stream);
    }

    private ModelTarget target() {
        AIModelProperties.ModelCandidate candidate = new AIModelProperties.ModelCandidate();
        candidate.setModel("test-model");
        return new ModelTarget("test-id", candidate, new AIModelProperties.ProviderConfig(), null);
    }
}
