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

package com.nageoffer.ai.ragent.infra.rerank;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.nageoffer.ai.ragent.framework.convention.RetrievedChunk;
import com.nageoffer.ai.ragent.infra.config.AIModelProperties;
import com.nageoffer.ai.ragent.infra.enums.ModelCapability;
import com.nageoffer.ai.ragent.infra.enums.ModelProvider;
import com.nageoffer.ai.ragent.infra.http.HttpMediaTypes;
import com.nageoffer.ai.ragent.infra.http.HttpResponseHelper;
import com.nageoffer.ai.ragent.infra.http.ModelClientErrorType;
import com.nageoffer.ai.ragent.infra.http.ModelClientException;
import com.nageoffer.ai.ragent.infra.http.ModelUrlResolver;
import com.nageoffer.ai.ragent.infra.http.UpstreamError;
import com.nageoffer.ai.ragent.infra.model.ModelTarget;
import com.nageoffer.ai.ragent.infra.trace.ModelGenerationSpans;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * 本地重排客户端（provider=ollama）
 * <p>
 * 调用 rag-local 自带的本地 CrossEncoder 服务（fastembed + bge-reranker-v2-m3-int8），
 * 接口形如 Jina / Cohere Rerank：POST /v1/rerank
 * <pre>
 * {"model":"...","query":"...","documents":["..."],"top_n":5}
 * -> {"results":[{"index":0,"relevance_score":0.98}, ...]}
 * </pre>
 * 与百炼客户端不同，这里解析顶层 {@code results}，不使用 {@code output.results}。
 * 分数已在服务端做过 sigmoid 归一化到 (0,1)，可直接配合证据闸门 {@code rag.search.evidence.min-rerank-score}。
 */
@Service
@Slf4j
@RequiredArgsConstructor
public class LocalRerankClient implements RerankClient {

    @Qualifier("syncHttpClient")
    private final OkHttpClient httpClient;

    @Override
    public String provider() {
        return ModelProvider.OLLAMA.getId();
    }

    @Override
    public List<RetrievedChunk> rerank(String query, List<RetrievedChunk> candidates, int topN, ModelTarget target) {
        if (candidates == null || candidates.isEmpty()) {
            return List.of();
        }

        List<RetrievedChunk> dedup = new ArrayList<>(candidates.size());
        Set<String> seen = new HashSet<>();
        for (RetrievedChunk rc : candidates) {
            if (seen.add(rc.getId())) {
                dedup.add(rc);
            }
        }

        if (topN <= 0) {
            return dedup;
        }

        return ModelGenerationSpans.trace(ModelCapability.RERANK, target.candidate().getProvider(), target.candidate().getModel(),
                () -> doRerank(query, dedup, Math.min(topN, dedup.size()), target));
    }

    private List<RetrievedChunk> doRerank(String query, List<RetrievedChunk> candidates, int topN, ModelTarget target) {
        AIModelProperties.ProviderConfig provider = HttpResponseHelper.requireProvider(target, provider());

        JsonObject reqBody = new JsonObject();
        reqBody.addProperty("model", HttpResponseHelper.requireModel(target, provider()));
        reqBody.addProperty("query", query);

        JsonArray documents = new JsonArray();
        for (RetrievedChunk each : candidates) {
            documents.add(each.getText() == null ? "" : each.getText());
        }
        reqBody.add("documents", documents);
        reqBody.addProperty("top_n", topN);

        Request.Builder builder = new Request.Builder()
                .url(ModelUrlResolver.resolveUrl(provider, target.candidate(), ModelCapability.RERANK))
                .post(RequestBody.create(reqBody.toString(), HttpMediaTypes.JSON));
        if (provider.getApiKey() != null && !provider.getApiKey().isBlank()) {
            builder.addHeader("Authorization", "Bearer " + provider.getApiKey());
        }

        JsonObject respJson;
        try (Response response = httpClient.newCall(builder.build()).execute()) {
            if (!response.isSuccessful()) {
                UpstreamError error = UpstreamError.read(response);
                throw new ModelClientException(provider() + " rerank 请求失败: " + error, error.errorType(), response.code());
            }
            respJson = HttpResponseHelper.parseJson(response.body(), provider());
        } catch (IOException e) {
            throw new ModelClientException(provider() + " rerank 请求失败: " + e.getMessage(), ModelClientErrorType.NETWORK_ERROR, null, e);
        }

        JsonArray results = respJson == null ? null : respJson.getAsJsonArray("results");
        if (results == null || results.isEmpty()) {
            throw new ModelClientException(provider() + " rerank results 为空", ModelClientErrorType.INVALID_RESPONSE, null);
        }

        List<RetrievedChunk> reranked = new ArrayList<>();
        Set<String> addedIds = new HashSet<>();
        for (JsonElement elem : results) {
            if (!elem.isJsonObject()) {
                continue;
            }
            JsonObject item = elem.getAsJsonObject();
            if (!item.has("index")) {
                continue;
            }
            int idx = item.get("index").getAsInt();
            if (idx < 0 || idx >= candidates.size()) {
                continue;
            }
            RetrievedChunk src = candidates.get(idx);
            if (!addedIds.add(src.getId())) {
                continue;
            }
            Float score = null;
            if (item.has("relevance_score") && !item.get("relevance_score").isJsonNull()) {
                score = item.get("relevance_score").getAsFloat();
            }
            RetrievedChunk hit = score != null
                    ? src.toBuilder().score(score).rerankScore(score).build()
                    : unscored(src);
            reranked.add(hit);
            if (reranked.size() >= topN) {
                break;
            }
        }

        if (reranked.size() < topN) {
            for (RetrievedChunk c : candidates) {
                if (addedIds.add(c.getId())) {
                    reranked.add(unscored(c));
                }
                if (reranked.size() >= topN) {
                    break;
                }
            }
        }
        return reranked;
    }

    /**
     * 未出分的候选压到 0 沉底，且不写 rerankScore，证据闸门据此认出未经过精排
     */
    private static RetrievedChunk unscored(RetrievedChunk chunk) {
        return chunk.toBuilder().score(0F).build();
    }
}
