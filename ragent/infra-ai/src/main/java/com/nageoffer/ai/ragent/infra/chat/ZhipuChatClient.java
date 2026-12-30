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
import com.nageoffer.ai.ragent.framework.convention.ChatRequest;
import com.nageoffer.ai.ragent.framework.trace.RagTraceNode;
import com.nageoffer.ai.ragent.infra.enums.ModelProvider;
import com.nageoffer.ai.ragent.infra.model.ModelTarget;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

/**
 * 智谱开放平台（BigModel）ChatClient
 * 本地新增：上游只内置了智谱的 VLM/Embedding 配置，未提供对话客户端；
 * 智谱 v4 接口与 OpenAI 兼容，思考开关为 thinking.type 对象（与 DeepSeek 同方言）
 */
@Slf4j
@Service
public class ZhipuChatClient extends AbstractOpenAIStyleChatClient {

    @Override
    public String provider() {
        return ModelProvider.ZHIPU.getId();
    }

    /**
     * 只在显式开启思考时下发 thinking 对象
     * <p>
     * 之前无条件下发 {@code thinking:{type:disabled}} 时，智谱 glm-4.5-flash（快速档兜底候选 glm-flash）
     * 在免费档会直接返回 HTTP 429 / code 1305「访问量过大」，导致兜底候选必然失败、模型路由跳过它；
     * 实测 glm-4-flash 不传该参数默认也不输出推理内容、响应与传 disabled 一致，因此关闭思考时直接走平台默认
     */
    @Override
    protected void customizeRequestBody(JsonObject body, ChatRequest request) {
        if (!Boolean.TRUE.equals(request.getThinking())) {
            return;
        }
        JsonObject thinking = new JsonObject();
        thinking.addProperty("type", "enabled");
        body.add("thinking", thinking);
    }

    @Override
    @RagTraceNode(name = "zhipu-chat", type = "LLM_PROVIDER")
    public String chat(ChatRequest request, ModelTarget target) {
        return doChat(request, target);
    }

    @Override
    public StreamCancellationHandle streamChat(ChatRequest request, StreamCallback callback, ModelTarget target) {
        return doStreamChat(request, callback, target);
    }
}
